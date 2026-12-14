//! Single-plane linear images. GTK owns a duplicate fd until import and a slot until release.
use ash::{ext, khr, vk};
use std::os::fd::{FromRawFd, IntoRawFd, OwnedFd};
use std::time::Duration;
use wgpu::{Adapter, Device, DeviceDescriptor, Queue, Texture};
use wgpu_hal::api::Vulkan;

const HANDLE: vk::ExternalMemoryHandleTypeFlags = vk::ExternalMemoryHandleTypeFlags::DMA_BUF_EXT;
const FORMAT: vk::Format = vk::Format::B8G8R8A8_UNORM;
const USAGE: vk::ImageUsageFlags = vk::ImageUsageFlags::TRANSFER_DST;
const EXTENSIONS: [&std::ffi::CStr; 2] = [
    khr::external_memory_fd::NAME,
    ext::external_memory_dma_buf::NAME,
];

#[repr(C)]
#[derive(Default)]
pub(crate) struct RookDmabufFrame {
    pub fd: i32,
    pub slot: u32,
    pub width: u32,
    pub height: u32,
    pub stride: u32,
    pub offset: u32,
    pub fourcc: u32,
    pub reserved: u32,
    pub modifier: u64,
}

// wgpu does not enable the export extensions on its default logical device.
pub(crate) fn open(adapter: &Adapter, desc: &DeviceDescriptor) -> Option<(Device, Queue)> {
    unsafe {
        let hal = adapter.as_hal::<Vulkan>()?;
        let caps = hal.physical_device_capabilities();
        if hal.shared_instance().instance_api_version() < vk::API_VERSION_1_1
            || caps.properties().api_version < vk::API_VERSION_1_1
            || !EXTENSIONS.iter().all(|e| caps.supports_extension(e))
        {
            return None;
        }
        let opened = hal
            .open_with_callback(
                desc.required_features,
                &desc.required_limits,
                &desc.memory_hints,
                Some(Box::new(|args| {
                    for ext in EXTENSIONS
                        .into_iter()
                        .chain([ext::queue_family_foreign::NAME])
                    {
                        if caps.supports_extension(ext) && !args.extensions.contains(&ext) {
                            args.extensions.push(ext);
                        }
                    }
                })),
            )
            .map_err(|e| eprintln!("Rook could not enable Vulkan DMA-BUF export: {e:?}"))
            .ok()?;
        adapter
            .create_device_from_hal::<Vulkan>(opened, desc)
            .map_err(|e| eprintln!("Rook could not open the Vulkan export device: {e}"))
            .ok()
    }
}

struct Image {
    device: Device,
    image: vk::Image,
    memory: vk::DeviceMemory,
}

impl Drop for Image {
    fn drop(&mut self) {
        // The device clone keeps the Vulkan handles alive, including on partial allocation failure.
        unsafe {
            let hal = self.device.as_hal::<Vulkan>().unwrap();
            let raw = hal.raw_device();
            raw.destroy_image(self.image, None);
            raw.free_memory(self.memory, None);
        }
    }
}

struct Slot {
    image: Image,
    fd: OwnedFd,
    size: [u32; 2],
    stride: u32,
    offset: u32,
    busy: bool,
    exported: bool,
}

impl Slot {
    fn new(device: &Device, size: [u32; 2]) -> Result<Self, vk::Result> {
        unsafe {
            let hal = device
                .as_hal::<Vulkan>()
                .ok_or(vk::Result::ERROR_EXTENSION_NOT_PRESENT)?;
            let raw = hal.raw_device();
            let instance = hal.shared_instance().raw_instance();
            let physical = hal.raw_physical_device();
            let mut external = vk::ExternalMemoryImageCreateInfo::default().handle_types(HANDLE);
            let info = vk::ImageCreateInfo::default()
                .image_type(vk::ImageType::TYPE_2D)
                .format(FORMAT)
                .extent(vk::Extent3D {
                    width: size[0],
                    height: size[1],
                    depth: 1,
                })
                .mip_levels(1)
                .array_layers(1)
                .samples(vk::SampleCountFlags::TYPE_1)
                .tiling(vk::ImageTiling::LINEAR)
                .usage(USAGE)
                .push_next(&mut external);
            let mut image = Image {
                device: device.clone(),
                image: raw.create_image(&info, None)?,
                memory: vk::DeviceMemory::null(),
            };
            let requirements = raw.get_image_memory_requirements(image.image);
            let types = instance.get_physical_device_memory_properties(physical);
            let index = (0..types.memory_type_count)
                .filter(|i| requirements.memory_type_bits & (1 << i) != 0)
                .max_by_key(|&i| {
                    let flags = types.memory_types[i as usize].property_flags;
                    (
                        flags.contains(
                            vk::MemoryPropertyFlags::HOST_VISIBLE
                                | vk::MemoryPropertyFlags::HOST_COHERENT,
                        ),
                        flags.contains(vk::MemoryPropertyFlags::DEVICE_LOCAL),
                    )
                })
                .ok_or(vk::Result::ERROR_FEATURE_NOT_PRESENT)?;
            let mut export = vk::ExportMemoryAllocateInfo::default().handle_types(HANDLE);
            let mut dedicated = vk::MemoryDedicatedAllocateInfo::default().image(image.image);
            image.memory = raw.allocate_memory(
                &vk::MemoryAllocateInfo::default()
                    .allocation_size(requirements.size)
                    .memory_type_index(index)
                    .push_next(&mut export)
                    .push_next(&mut dedicated),
                None,
            )?;
            raw.bind_image_memory(image.image, image.memory, 0)?;
            let plane = raw.get_image_subresource_layout(
                image.image,
                vk::ImageSubresource::default().aspect_mask(vk::ImageAspectFlags::COLOR),
            );
            let fd = khr::external_memory_fd::Device::new(instance, raw).get_memory_fd(
                &vk::MemoryGetFdInfoKHR::default()
                    .memory(image.memory)
                    .handle_type(HANDLE),
            )?;
            let fd = OwnedFd::from_raw_fd(fd);
            Ok(Self {
                image,
                fd,
                size,
                stride: plane
                    .row_pitch
                    .try_into()
                    .map_err(|_| vk::Result::ERROR_FORMAT_NOT_SUPPORTED)?,
                offset: plane
                    .offset
                    .try_into()
                    .map_err(|_| vk::Result::ERROR_FORMAT_NOT_SUPPORTED)?,
                busy: false,
                exported: false,
            })
        }
    }

    fn copy(&mut self, queue: &Queue, source: &Texture, width: u32, height: u32) -> Option<()> {
        let device = &self.image.device;
        let mut encoder = device.create_command_encoder(&Default::default());
        encoder.transition_resources(
            std::iter::empty(),
            std::iter::once(wgpu::TextureTransition {
                texture: source,
                selector: None,
                state: wgpu::TextureUses::COPY_SRC,
            }),
        );
        let transition = encoder.finish();
        let mut encoder = device.create_command_encoder(&Default::default());
        // wgpu tracks the source. Only this slot owns and transitions the external image.
        unsafe {
            let hal = device.as_hal::<Vulkan>()?;
            let raw = hal.raw_device();
            let src = source.as_hal::<Vulkan>()?.raw_handle();
            let local = hal.queue_family_index();
            let external = if hal
                .enabled_device_extensions()
                .contains(&ext::queue_family_foreign::NAME)
            {
                vk::QUEUE_FAMILY_FOREIGN_EXT
            } else {
                vk::QUEUE_FAMILY_EXTERNAL
            };
            let range = vk::ImageSubresourceRange::default()
                .aspect_mask(vk::ImageAspectFlags::COLOR)
                .level_count(1)
                .layer_count(1);
            let barrier = vk::ImageMemoryBarrier::default()
                .image(self.image.image)
                .subresource_range(range);
            let acquire = barrier
                .old_layout(if self.exported {
                    vk::ImageLayout::GENERAL
                } else {
                    vk::ImageLayout::UNDEFINED
                })
                .new_layout(vk::ImageLayout::TRANSFER_DST_OPTIMAL)
                .src_queue_family_index(if self.exported { external } else { local })
                .dst_queue_family_index(local)
                .dst_access_mask(vk::AccessFlags::TRANSFER_WRITE);
            let release = barrier
                .old_layout(vk::ImageLayout::TRANSFER_DST_OPTIMAL)
                .new_layout(vk::ImageLayout::GENERAL)
                .src_queue_family_index(local)
                .dst_queue_family_index(external)
                .src_access_mask(vk::AccessFlags::TRANSFER_WRITE);
            let layer = vk::ImageSubresourceLayers::default()
                .aspect_mask(vk::ImageAspectFlags::COLOR)
                .layer_count(1);
            let region = vk::ImageCopy::default()
                .src_subresource(layer)
                .dst_subresource(layer)
                .extent(vk::Extent3D {
                    width,
                    height,
                    depth: 1,
                });
            encoder.as_hal_mut::<Vulkan, _, _>(|enc| {
                let cmd = enc?.raw_handle();
                raw.cmd_pipeline_barrier(
                    cmd,
                    vk::PipelineStageFlags::TOP_OF_PIPE,
                    vk::PipelineStageFlags::TRANSFER,
                    vk::DependencyFlags::empty(),
                    &[],
                    &[],
                    &[acquire],
                );
                raw.cmd_copy_image(
                    cmd,
                    src,
                    vk::ImageLayout::TRANSFER_SRC_OPTIMAL,
                    self.image.image,
                    vk::ImageLayout::TRANSFER_DST_OPTIMAL,
                    &[region],
                );
                raw.cmd_pipeline_barrier(
                    cmd,
                    vk::PipelineStageFlags::TRANSFER,
                    vk::PipelineStageFlags::BOTTOM_OF_PIPE,
                    vk::DependencyFlags::empty(),
                    &[],
                    &[],
                    &[release],
                );
                Some(())
            })?;
        }
        let submission = queue.submit([transition, encoder.finish()])?;
        // The ABI has no fence fd. Complete this copy before GTK can import its descriptor.
        device
            .poll(wgpu::PollType::Wait {
                submission_index: Some(submission),
                timeout: Some(Duration::from_secs(2)),
            })
            .ok()?;
        self.exported = true;
        Some(())
    }
}

pub(crate) struct Pool {
    slots: [Slot; 3],
    size: [u32; 2],
    max_extent: [u32; 2],
}

impl Pool {
    pub fn new(device: &Device) -> Option<Self> {
        let max_extent = unsafe {
            let hal = device.as_hal::<Vulkan>()?;
            let shared = hal.shared_instance();
            if shared.instance_api_version() < vk::API_VERSION_1_1
                || !EXTENSIONS
                    .iter()
                    .all(|ext| hal.enabled_device_extensions().contains(ext))
            {
                return None;
            }
            let raw_instance = shared.raw_instance();
            let physical = hal.raw_physical_device();
            if raw_instance.get_physical_device_properties(physical).api_version
                < vk::API_VERSION_1_1
            {
                return None;
            }
            let mut input =
                vk::PhysicalDeviceExternalImageFormatInfo::default().handle_type(HANDLE);
            let info = vk::PhysicalDeviceImageFormatInfo2::default()
                .format(FORMAT)
                .ty(vk::ImageType::TYPE_2D)
                .tiling(vk::ImageTiling::LINEAR)
                .usage(USAGE)
                .push_next(&mut input);
            let mut result = vk::ExternalImageFormatProperties::default();
            let mut props = vk::ImageFormatProperties2::default().push_next(&mut result);
            raw_instance
                .get_physical_device_image_format_properties2(physical, &info, &mut props)
                .map_err(|e| eprintln!("Rook linear DMA-BUF format unavailable: {e:?}"))
                .ok()?;
            let extent = props.image_format_properties.max_extent;
            if !result
                .external_memory_properties
                .external_memory_features
                .contains(vk::ExternalMemoryFeatureFlags::EXPORTABLE)
            {
                eprintln!("Rook cannot export a linear BGRA DMA-BUF on this adapter");
                return None;
            }
            [extent.width, extent.height]
        };
        let size = [1024; 2];
        if size[0] > max_extent[0] || size[1] > max_extent[1] {
            return None;
        }
        let allocate = || {
            Slot::new(device, size)
                .map_err(|e| eprintln!("Rook DMA-BUF allocation failed: {e:?}"))
                .ok()
        };
        Some(Self {
            slots: [allocate()?, allocate()?, allocate()?],
            size,
            max_extent,
        })
    }

    pub fn available(&mut self, width: u32, height: u32) -> Option<usize> {
        let index = self.slots.iter().position(|s| !s.busy)?;
        let size = crate::raster::grow(self.size, width, height);
        if size[0] > self.max_extent[0] || size[1] > self.max_extent[1] {
            return None;
        }
        let slot = &mut self.slots[index];
        if slot.size != size {
            *slot = Slot::new(&slot.image.device, size)
                .map_err(|e| eprintln!("Rook DMA-BUF resize failed: {e:?}"))
                .ok()?;
        }
        self.size = size;
        Some(index)
    }

    #[cfg(test)]
    pub(crate) fn set_max_extent_for_test(&mut self, max_extent: [u32; 2]) {
        self.max_extent = max_extent;
    }

    #[cfg(test)]
    pub(crate) fn max_extent(&self) -> [u32; 2] {
        self.max_extent
    }

    pub fn export(
        &mut self,
        index: usize,
        queue: &Queue,
        source: &Texture,
        width: u32,
        height: u32,
    ) -> Option<RookDmabufFrame> {
        let slot = &mut self.slots[index];
        let fd = slot.fd.try_clone().ok()?;
        slot.copy(queue, source, width, height)?;
        slot.busy = true;
        Some(RookDmabufFrame {
            fd: fd.into_raw_fd(),
            slot: index as u32,
            width,
            height,
            stride: slot.stride,
            offset: slot.offset,
            fourcc: 0x34325241,
            reserved: 0,
            modifier: 0,
        })
    }

    pub fn release(&mut self, slot: u32) {
        if let Some(image) = self.slots.get_mut(slot as usize) {
            image.busy = false;
        }
    }
}
