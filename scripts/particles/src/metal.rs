//! Validate the shader modules and translate all entry points on non-Apple build hosts.
use naga::{back::msl, front::wgsl, valid};

pub fn translate() {
    for source in [crate::gpu::SHADER, include_str!("diagram.wgsl")] {
        let module =
            wgsl::parse_str(source).unwrap_or_else(|e| panic!("{}", e.emit_to_string(source)));
        let info =
            valid::Validator::new(valid::ValidationFlags::all(), msl::supported_capabilities())
                .validate(&module)
                .unwrap_or_else(|e| panic!("{}", e.emit_to_string(source)));
        let mut resources = msl::EntryPointResources {
            sizes_buffer: Some(30),
            ..Default::default()
        };
        for (_, global) in module.global_variables.iter() {
            let Some(binding) = global.binding else {
                continue;
            };
            let slot = binding.binding as u8;
            let mut target = msl::BindTarget::default();
            match module.types[global.ty].inner {
                naga::TypeInner::Image { .. } => target.texture = Some(slot),
                naga::TypeInner::Sampler { .. } => {
                    target.sampler = Some(msl::BindSamplerTarget::Resource(slot))
                }
                _ => {
                    target.buffer = Some(slot);
                    target.mutable = matches!(global.space,naga::AddressSpace::Storage{access} if access.contains(naga::StorageAccess::STORE));
                }
            }
            resources.resources.insert(binding, target);
        }
        let opts = msl::Options {
            lang_version: (2, 4),
            fake_missing_bindings: false,
            per_entry_point_map: module
                .entry_points
                .iter()
                .map(|p| (p.name.clone(), resources.clone()))
                .collect(),
            ..Default::default()
        };
        let (code, result) = msl::write_string(&module, &info, &opts, &Default::default()).unwrap();
        let names = result
            .entry_point_names
            .into_iter()
            .collect::<Result<Vec<_>, _>>()
            .unwrap();
        assert_eq!(names.len(), module.entry_points.len());
        if source == crate::gpu::SHADER {
            for name in ["planet_label", "label_ink"] {
                assert!(module.entry_points.iter().any(|entry| entry.name == name));
            }
        }
        println!(
            "MSL translation, {} bytes, {}",
            code.len(),
            names.join(", ")
        );
    }
}
