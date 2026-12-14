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

// The image contains tightly packed premultiplied BGRA. Width zero advances only the simulation.
// cx, cy and top use physical pixels. Scale gives physical pixels per logical pixel.
// Pass NULL, 0, NULL to skip layout. A short buffer returns false and reports the required byte count.
// Retrieve the same layout with rook_engine_layout without advancing time again.
bool rook_engine_step_render_rgba(EngineHandle *handle, float dt_sec, uint32_t width, uint32_t height,
    float scale, float cx, float cy, uint8_t *out_rgba, size_t out_rgba_len,
    uint8_t *out_layout, size_t out_layout_cap, size_t *out_layout_len);
bool rook_engine_layout(EngineHandle *handle, uint8_t *out_layout, size_t out_layout_cap, size_t *out_layout_len);
int32_t rook_engine_hit_test(EngineHandle *handle, float x, float y);

#ifdef __APPLE__
// Keep the CAMetalLayer alive until the main thread frees the handle.
typedef struct MetalEngine MetalEngine;
MetalEngine *rook_metal_engine_new(void *layer, const uint8_t *manifest_json, size_t manifest_len);
bool rook_metal_engine_command(MetalEngine *state, const uint8_t *cmd_json, size_t cmd_len);
bool rook_metal_engine_tick(MetalEngine *state, float dt_sec, uint32_t width, uint32_t height,
    float scale, float top, uint8_t *out_layout, size_t out_layout_cap, size_t *out_layout_len);
int32_t rook_metal_engine_hit_test(MetalEngine *state, float x, float y);
void rook_metal_engine_free(MetalEngine *state);
#endif

/*
Send one object per command.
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
{"cmd":"orbit_fit","ox":0,"oy":0,"scale":1,"crescent_ox":0,"crescent_oy":40,"crescent_scale":1,"crescent_flip":false}
{"cmd":"origin","x":346,"y":320}         Set the logical Metal surface origin. Omit both coordinates to reset.
{"cmd":"carry","x":1,"y":0}             Apply a window movement in logical pixels.
{"cmd":"viewport","value":"wide"}        wide, compact or auto

Layout capabilities include "orbit_fit" for legacy hosts and "orbit_fit_v2" for smooth fitted ellipses.
Use orbit_fit_v2 before sending Peek geometry. The scale range is 0.8 to 1. Omit all fit fields to reset.
The engine applies a closed fit immediately and eases live changes. Check "origin" and "carry" before use.
Unknown commands with "optional":true log a warning and succeed without changing the engine.
A rejected command returns false. Hosts can continue using the handle.

The roster accepts 0 to 16 planets. Each needs a unique string or uint32 id.
Omit seat for even spacing. Seats use radians. Moons accept up to six relative sizes.
Family 0 is gold, 1 Codex, 2 Antigravity and 3 Claude. Kind selects a numeric grain template.
Planet indices start at zero. The host draws labels within the reported spans.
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
