#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

// One thread owns each handle. Pass disjoint buffers valid for the call.
// A null manifest with length zero selects Devs. All JSON uses UTF-8 without a trailing NUL.
typedef struct EngineHandle EngineHandle;
EngineHandle *rook_engine_new(const uint8_t *manifest_json, size_t manifest_len);
void rook_engine_free(EngineHandle *handle);
bool rook_engine_command(EngineHandle *handle, const uint8_t *cmd_json, size_t cmd_len);

// Labels use premultiplied RGBA8. The scale gives bitmap pixels per logical pixel.
bool rook_engine_set_label(EngineHandle *handle,
    const uint8_t *thread_id, size_t thread_id_len,
    const uint8_t *rgba, size_t rgba_len,
    uint32_t width, uint32_t height, float logical_scale);
bool rook_engine_clear_label(EngineHandle *handle,
    const uint8_t *thread_id, size_t thread_id_len);

// The image contains tightly packed premultiplied BGRA. Width zero advances only the simulation.
// cx, cy and top use physical pixels. Scale gives physical pixels per logical pixel.
// Pass NULL, 0, NULL to skip layout. A short buffer returns false and reports the required byte count.
// Retrieve the same layout with rook_engine_layout without advancing time again.
bool rook_engine_step_render_rgba(EngineHandle *handle, float dt_sec, uint32_t width, uint32_t height,
    float scale, float cx, float cy, uint8_t *out_rgba, size_t out_rgba_len,
    uint8_t *out_layout, size_t out_layout_cap, size_t *out_layout_len);
// A ready frame includes its own dimensions and layout. During warmup only the current layout is available.
bool rook_engine_step_render_async_rgba(EngineHandle *handle, float dt_sec,
    uint32_t width, uint32_t height, float scale, float cx, float cy,
    uint8_t *out_rgba, size_t out_rgba_len,
    uint32_t *out_width, uint32_t *out_height, bool *out_ready,
    uint8_t *out_layout, size_t out_layout_cap, size_t *out_layout_len);

#ifdef __linux__
typedef struct RookDmabufFrame {
    int32_t fd;          // The caller closes this descriptor after import.
    uint32_t slot;       // Release the slot when the consumer finishes.
    uint32_t width;
    uint32_t height;
    uint32_t stride;
    uint32_t offset;
    uint32_t fourcc;     // DRM_FORMAT_ARGB8888, premultiplied BGRA8 on little-endian hosts.
    uint32_t reserved;
    uint64_t modifier;
} RookDmabufFrame;

bool rook_engine_step_render_dmabuf(EngineHandle *handle, float dt_sec,
    uint32_t width, uint32_t height, float scale, float cx, float cy,
    RookDmabufFrame *out_frame,
    uint8_t *out_layout, size_t out_layout_cap, size_t *out_layout_len);
void rook_engine_dmabuf_release(EngineHandle *handle, uint32_t slot);
#endif

bool rook_engine_layout(EngineHandle *handle, uint8_t *out_layout, size_t out_layout_cap, size_t *out_layout_len);
int32_t rook_engine_hit_test(EngineHandle *handle, float x, float y);
// The thread hit tests return the UTF-8 byte count, or zero on a miss or a legacy numeric ID.
// A null or short buffer receives no bytes. The result has no trailing NUL.
size_t rook_engine_hit_test_thread(EngineHandle *handle, float x, float y, uint8_t *out, size_t cap);

#ifdef __APPLE__
// Keep the CAMetalLayer alive until the main thread frees the handle.
typedef struct MetalEngine MetalEngine;
MetalEngine *rook_metal_engine_new(void *layer, const uint8_t *manifest_json, size_t manifest_len);
bool rook_metal_engine_command(MetalEngine *state, const uint8_t *cmd_json, size_t cmd_len);
bool rook_metal_engine_set_label(MetalEngine *state,
    const uint8_t *thread_id, size_t thread_id_len,
    const uint8_t *rgba, size_t rgba_len,
    uint32_t width, uint32_t height, float logical_scale);
bool rook_metal_engine_clear_label(MetalEngine *state,
    const uint8_t *thread_id, size_t thread_id_len);
bool rook_metal_engine_layout(MetalEngine *state, uint8_t *out_layout, size_t cap, size_t *len);
bool rook_metal_engine_tick(MetalEngine *state, float dt_sec, uint32_t width, uint32_t height,
    float scale, float top, uint8_t *out_layout, size_t out_layout_cap, size_t *out_layout_len);
int32_t rook_metal_engine_hit_test(MetalEngine *state, float x, float y);
size_t rook_metal_engine_hit_test_thread(MetalEngine *state, float x, float y, uint8_t *out, size_t cap);
void rook_metal_engine_free(MetalEngine *state);
#endif

/*
Send one UTF-8 JSON object per command. Check layout.capabilities before using new commands.
"scene_snapshot_v3" accepts one atomic scene revision. "effects_v3" accepts named one-shot events.
"neural_synapse_v1" supports the points manifest selector "choreography":"neural_synapse".
The optional child_ids array aligns with moons. Missing child IDs use their sibling index.
Use status "asking" until the thread receives an answer. Set orrery.persistent_labels for Peek.
If a planet has compact_index, display this one-based number until the user focuses the name.
"shimmer" enables containment_break. Older engines accept the individual commands below.

{"cmd":"snapshot","revision":1,"mode":"peek",
 "bounds":{"x":0,"y":0,"width":1280,"height":800,"anchor":{"x":640,"y":400},
           "drag":{"state":"tether","dx":12,"dy":4},"carry":{"x":1,"y":0}},
 "origin":{"x":346,"y":320},"viewport":"auto","offset_y":0,
 "rest_y":0,"form_y":0,"orbit_y":0,"loop_scale":1,
 "orbit_fit":{"arc":0,"span":6.283185307179586,"scale":1,"fy":0,"left":-346,"right":346},
 "voice":{"state":"speaking","level":0.7},
 "threads":[{"id":"t1","size":1,"family":2,"rhythm":1,"lap":30,"seed":42,
             "moons":[0.21,0.18],"name_half":36,"kind":3,"status":"working"}],
 "orrery":{"want_open":true,"crescent":false,"hovered_thread_id":"t1"},
 "theme":"dark","colors":"gold","reduced_motion":false}

The revision is a required uint64. The engine ignores repeated or older revisions on the same handle.
Invalid snapshots leave the previous scene intact. Omitted fields use these defaults.
- mode accepts overlay (default), peek, panel or companion.
- bounds uses logical pixels. The work area starts at x,y and has nonnegative width and height.
  The optional anchor uses work-area coordinates. Only an explicit origin changes the surface origin.
  If no command has set the origin, the tick supplies it.
  drag.state accepts idle (default), tether with dx and dy, free or settling.
  carry supplies the window displacement since the last revision. Omit it when stationary.
- viewport accepts auto (default), compact or wide. All offsets default to zero.
  loop_scale accepts 0.1 to 2 and defaults to 1. An empty orbit_fit resets the fit.
- voice selects one of {"state":"rest"} (default), {"form":"helix"}, {"activity":"Read"},
  {"frame":{"width":384,"height":192}} or {"diagram":{"plan":...}}.
  The diagram also accepts {"path":"diagram.z"} or {} for the built-in diagram.
  Use {"keep":true} to retain the current selection without repeating the diagram plan.
  Frame width is 48 to 736 and height is 48 to 240. Supply rms or level for each fresh audio sample.
  Unchanged selections keep their clocks. Use step and clear for diagram playback.
- threads defaults to []. It accepts up to 16 unique, nonempty string IDs of up to 800 UTF-8 bytes.
  The engine assigns seats. size defaults to 1 and accepts (0,10]. rhythm defaults to 1.
  lap defaults to the template period and must be at least 0.01. name_half defaults to zero.
  seed and kind are optional uint32 values. The ID supplies the default seed. Family defaults to 0.
  moons defaults to [] and accepts up to six sizes in (0,2]. status is an optional string.
  A returning planet stays in the roster as landed until its last grains leave the layout.
- want_open, crescent and reduced_motion default to false. A null hovered_thread_id clears hover.
  theme accepts dark (default) or light. colors accepts gold (default) or family.

{"cmd":"effect","effect":"launch","event_id":1,"thread_id":"t1"}
{"cmd":"effect","effect":"send","event_id":2,"thread_id":"t1"}
{"cmd":"effect","effect":"complete","event_id":3,"thread_id":"t1"}
{"cmd":"effect","effect":"shimmer","event_id":4,"kind":"containment_break"}

Use a distinct uint64 event_id per handle. Rust remembers the last 256 IDs and all pending events.
Only launch starts a birth. Events wait for their thread. Removing a thread cancels its pending events.
Pending events expire after 240 ticks. Closing the orbit cancels pending sends.
Send waits until the requested orbit fully opens. Multiple sends fire on successive ticks.
Shimmer lasts 24 simulation ticks. The fifth concurrent effect replaces the oldest.
Unknown effect names and shimmer kinds log a warning and succeed. The shorthand {"cmd":"shimmer"}
starts a new sweep on each call. Use the named event when a host may retry.

Legacy commands share the same scene and simulation clock.
{"cmd":"state","state":"listening"}      Use the pack's state and icon mappings.
{"cmd":"form","form":"helix"}            Select a form directly.
{"cmd":"activity","activity":"Read"}     Use the activity key from activities.txt.
{"cmd":"mic_rms","value":0.06}
{"cmd":"speech_level","value":0.7}
{"cmd":"theme","value":"light"}          light or dark
{"cmd":"manifest","manifest":{"kind":"points","look":{"bloom_strength":0.3}}}
{"cmd":"frame","width":384,"height":192}
{"cmd":"diagram","path":"diagram.z"}     Omit path for the built-in diagram. Use the diagram.py format.
{"cmd":"step","index":1}                 Nodes start at one. Zero lights the full diagram.
{"cmd":"clear"}
{"cmd":"roster","planets":[{"id":"t1","seat":1.57,"size":1,"rhythm":1,"lap":30,"family":2,
                            "moons":[0.21,0.18],"name_half":36,"kind":3,"seed":42}]}
{"cmd":"orrery","open":true,"crescent":false}  crescent=true shows the top half-crescent hover peek and fades out cleanly
{"cmd":"colors","value":"family"}        family or gold
{"cmd":"hover","index":0}                Use null to clear.
{"cmd":"throw","index":0}                Throw when fully open.
{"cmd":"bang","index":0}
{"cmd":"return","index":0}
{"cmd":"offset_y","value":12}            Shift the whole viewport.
{"cmd":"rest_y","value":-380}            Move the loop and rebase existing grains by the change.
{"cmd":"loop_scale","value":1}           Scale the loop from 0.1 to 2. Default 1.
{"cmd":"form_y","value":0}               Move non-loop targets.
{"cmd":"orbit_y","value":-380}           Set the Orrery centre.
{"cmd":"orbit_fit2","arc":0,"span":3.141592653589793,"scale":1,"fy":0,"left":-346,"right":346}
{"cmd":"orbit_fit","ox":0,"oy":0,"scale":1,"crescent_ox":0,"crescent_oy":40,"crescent_scale":1,"crescent_flip":false}
{"cmd":"origin","x":346,"y":320}         Set the logical Metal surface origin. Omit both coordinates to reset.
{"cmd":"carry","x":1,"y":0}             Apply a window movement in logical pixels.
{"cmd":"viewport","value":"wide"}        wide, compact or auto

Check "orbit_fit2" before sending angular windows. The arc centre and span use radians, with zero pointing down.
The scale range is 0.8 to 1. Omit all fit fields to reset. Older offset commands retain "orbit_fit_v2".
Panel snapshots close the orbit immediately. The task list owns the planets in this mode.
The engine applies a closed fit immediately and eases live changes. Check "origin" and "carry" before use.
Unknown commands with "optional":true log a warning and succeed without changing the engine.
A rejected command returns false. Hosts can continue using the handle.

The roster accepts 0 to 16 planets. Each needs a unique string or uint32 id.
Omit seat for even spacing. Seats use radians. Moons accept up to six relative sizes.
Family 0 is gold, 1 Codex, 2 Antigravity and 3 Claude. Kind selects a numeric grain template.
Planet indices start at zero. The engine centres uploaded labels within the reported spans.
All Y commands default to zero. Layout offset_y includes orbit_y and the viewport shift.
Coordinates use logical pixels relative to (cx,cy) or (width/2,top).
The hit test returns -1 for a miss or during transitions.

{"form":"loop","wide":true,"compact":false,"active":true,"open":1,"closing":false,
 "hover":-1,"offset_y":0,"planets":[{"id":"t1","index":0,"x":12,"y":90,"depth":1,
 "radius":17,"label_left":-24,"label_right":48,"label_top":131,"label_alpha":0.9,
 "behind":false,"moons":2}]}
*/
#ifdef __cplusplus
}
#endif
