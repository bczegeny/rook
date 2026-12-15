#import <QuartzCore/QuartzCore.h>
#import <QuartzCore/CAMetalLayer.h>
#import <Metal/Metal.h>
#import <CoreText/CoreText.h>
#import <CoreVideo/CoreVideo.h>
#include <stdatomic.h>
#import "../../scripts/particles/rook_particles.h"
#include <math.h>
#include <string.h>

// The helper builds without Clang modules. Request the same framework links here.
__asm__(".linker_option \"-framework\", \"CoreVideo\"\n"
        ".linker_option \"-framework\", \"CoreText\"");

// Older static libraries still draw the planets under WebKit's labels.
extern bool rook_metal_engine_set_label(MetalEngine *, const uint8_t *, size_t, const uint8_t *,
                                        size_t, uint32_t, uint32_t, float) __attribute__((weak_import));
extern bool rook_metal_engine_clear_label(MetalEngine *, const uint8_t *, size_t) __attribute__((weak_import));
extern size_t rook_metal_engine_hit_test_thread(MetalEngine *, float, float, uint8_t *, size_t)
    __attribute__((weak_import));

// Offscreen drawables can complete with a zero presentation timestamp.
@interface DustLayer : CAMetalLayer
@property(nonatomic, strong) NSMutableArray<NSNumber *> *samples;
@property(nonatomic, strong) NSMutableArray<NSNumber *> *callbacks;
@end

@implementation DustLayer
- (id<CAMetalDrawable>)nextDrawable {
    id<CAMetalDrawable> drawable = [super nextDrawable];
    NSMutableArray *times = self.samples;
    if (times) {
        NSMutableArray *callbacks = self.callbacks;
        [drawable addPresentedHandler:^(id<MTLDrawable> frame) {
            @synchronized(times) {
                [callbacks addObject:@(CACurrentMediaTime())];
                if (frame.presentedTime > 0) [times addObject:@(frame.presentedTime)];
            }
        }];
    }
    return drawable;
}
@end

@interface MetalDust : NSView <WKScriptMessageHandlerWithReply>
@property(nonatomic, weak) WKWebView *webView;
@property(nonatomic, assign) NSUInteger frames;
@property(nonatomic, assign) BOOL peek;
@property(nonatomic, assign) BOOL spatialDragging;
@property(nonatomic, assign) BOOL planetHit;
- (void)applySurface:(NSArray *)surface;
- (void)applyStage:(NSArray *)stage;
- (BOOL)planetAtPoint:(NSPoint)point;
- (void)displayAt:(CFTimeInterval)time;
- (void)stop;
@end

// Both links retain this proxy. Only the main thread reads its weak view.
@interface DustClock : NSObject {
@public
    atomic_bool pending;
    atomic_uint_fast64_t hostTime;
}
@property(nonatomic, weak) MetalDust *view;
@end

@implementation DustClock
- (void)frame:(CADisplayLink *)link API_AVAILABLE(macos(14.0)) {
    [self.view displayAt:link.targetTimestamp];
}
@end

@implementation MetalDust {
    MetalEngine *_engine;
    DustClock *_clock;
    CADisplayLink *_displayLink;
    CVDisplayLinkRef _videoLink;
    CFTimeInterval _lastTick, _lastPush;
    NSMutableData *_layout;
    NSData *_sent;
    NSDictionary *_discrete, *_origin;
    NSArray *_surface, *_stage;
    NSRect _rect;
    NSSize _tier;
    NSPoint _anchor;
    uint32_t _width, _height;
    CGFloat _logicalTop, _backingScale;
    float _scale, _top;
    BOOL _failed, _pending, _dirty, _gpuLabels, _interactive, _hasOrigin;
}

- (CALayer *)makeBackingLayer { return [DustLayer layer]; }

- (void)invalidateClock {
    _clock.view = nil;
    _clock = nil;
    if (@available(macOS 14.0, *)) [_displayLink invalidate];
    _displayLink = nil;
    if (_videoLink) {
        CVDisplayLinkStop(_videoLink);
        CFRelease(_videoLink);
        _videoLink = NULL;
    }
}

- (BOOL)startClock {
    DustClock *clock = [DustClock new];
    clock.view = self;
    _clock = clock;
    _lastTick = CACurrentMediaTime();
    if (@available(macOS 14.0, *)) {
        _displayLink = [self displayLinkWithTarget:clock selector:@selector(frame:)];
        if (_displayLink) {
            float hz = self.window.screen.maximumFramesPerSecond ?: 60;
            _displayLink.preferredFrameRateRange = CAFrameRateRangeMake(MIN(60, hz), hz, hz);
            [_displayLink addToRunLoop:NSRunLoop.mainRunLoop forMode:NSRunLoopCommonModes];
            return YES;
        }
    }
    CGDirectDisplayID display = [self.window.screen.deviceDescription[@"NSScreenNumber"] unsignedIntValue];
    if (CVDisplayLinkCreateWithCGDisplay(display ?: CGMainDisplayID(), &_videoLink) != kCVReturnSuccess) return NO;
    atomic_init(&clock->pending, false);
    atomic_init(&clock->hostTime, 0);
    double frequency = CVGetHostClockFrequency();
    // The copied handler owns the proxy until the last callback returns, including during a screen change.
    CVReturn status = CVDisplayLinkSetOutputHandler(_videoLink, ^CVReturn(CVDisplayLinkRef link,
        const CVTimeStamp *now, const CVTimeStamp *output, CVOptionFlags flags, CVOptionFlags *outFlags) {
        (void)link; (void)now; (void)flags; (void)outFlags;
        atomic_store(&clock->hostTime, output->hostTime);
        if (!atomic_exchange(&clock->pending, true)) {
            dispatch_async(dispatch_get_main_queue(), ^{
                [clock.view displayAt:atomic_load(&clock->hostTime) / frequency];
                atomic_store(&clock->pending, false);
            });
        }
        return kCVReturnSuccess;
    });
    return status == kCVReturnSuccess && CVDisplayLinkStart(_videoLink) == kCVReturnSuccess;
}

- (void)screenChanged:(NSNotification *)note {
    (void)note;
    if (!self.window) return;
    CGFloat scale = self.window.backingScaleFactor;
    if (!(scale > 0 && scale <= 4)) scale = _scale > 0 ? _scale : 1;
    if (_engine && _backingScale != scale) {
        NSString *script = [NSString stringWithFormat:@"window.RookPresence?._onMetalScale?.(%@)", @(scale)];
        [self.webView evaluateJavaScript:script completionHandler:nil];
    }
    _scale = _backingScale = scale;
    _dirty = YES;
    if (_engine && !self.hidden) {
        [self invalidateClock];
        if (![self startClock]) [self fail];
    }
}

- (void)viewDidMoveToWindow {
    [super viewDidMoveToWindow];
    NSNotificationCenter *center = NSNotificationCenter.defaultCenter;
    [center removeObserver:self name:NSWindowDidChangeScreenNotification object:nil];
    if (self.window) {
        [center addObserver:self selector:@selector(screenChanged:) name:NSWindowDidChangeScreenNotification object:self.window];
        [self screenChanged:nil];
    } else [self invalidateClock];
}

- (void)viewDidChangeBackingProperties {
    [super viewDidChangeBackingProperties];
    [self screenChanged:nil];
}

- (void)dealloc {
    [self invalidateClock];
    if (_engine) rook_metal_engine_free(_engine);
}

- (void)pause {
    [self invalidateClock];
    _planetHit = NO;
    self.hidden = YES;
}

- (void)stop {
    [self pause];
    if (_engine) rook_metal_engine_free(_engine);
    _engine = NULL;
    _sent = _layout = nil;
    _discrete = _origin = nil;
    _surface = _stage = nil;
    _tier = NSZeroSize;
    _gpuLabels = _interactive = _pending = _hasOrigin = NO;
    _frames = 0;
}

- (void)fail {
    _failed = YES;
    [self stop];
    [self.webView evaluateJavaScript:@"window.RookPresence?._metalFailed()" completionHandler:nil];
}

- (void)displayAt:(CFTimeInterval)time {
    @try { if (![self tick:time]) [self fail]; }
    @catch (NSException *exception) {
        NSLog(@"Rook Metal: %@", exception.name);
        [self fail];
    }
}

- (BOOL)tick:(CFTimeInterval)now {
    float dt = fmin(0.1, fmax(0, now - _lastTick));
    _lastTick = now;
    if (_dirty && ![self commitSurface]) return NO;
    size_t len = 0;
    if (!rook_metal_engine_tick(_engine, dt, _width, _height, _scale, _top,
                                _layout.mutableBytes, _layout.length, &len)) {
        // Rust already presented this frame. Give the next tick room for the full snapshot.
        if (len <= _layout.length || len > 1024 * 1024) return NO;
        _layout.length = len;
        return YES;
    }
    _frames++;
    if (_pending || (_sent && !_gpuLabels && now - _lastPush < 1.0 / 30.0)) return YES;
    if (!len || len > _layout.length) return NO;
    if (_sent.length == len && !memcmp(_sent.bytes, _layout.bytes, len)) return YES;
    _sent = [NSData dataWithBytes:_layout.bytes length:len];
    NSDictionary *layout = [NSJSONSerialization JSONObjectWithData:_sent options:0 error:nil];
    if (![layout isKindOfClass:NSDictionary.class]) return NO;
    NSArray *caps = layout[@"capabilities"];
    _gpuLabels = [caps containsObject:@"gpu_labels_v3"];
    if (_gpuLabels && (!rook_metal_engine_set_label || !rook_metal_engine_clear_label)) {
        NSMutableArray *available = caps.mutableCopy;
        [available removeObject:@"gpu_labels_v3"];
        NSMutableDictionary *legacy = layout.mutableCopy;
        legacy[@"capabilities"] = available;
        layout = legacy;
        _gpuLabels = NO;
    }
    if (_gpuLabels) {
        // Keep the actual transition edge in the message. Ignore changing coordinates and intermediate fractions,
        // except the single hovered planet's label geometry so its detail tooltip stays live.
        NSMutableDictionary *state = [NSMutableDictionary dictionary];
        for (NSString *key in @[@"form", @"wide", @"compact", @"active", @"closing", @"hover",
                                @"offset_y", @"orbit_flip", @"capabilities", @"diagram", @"labels"]) {
            if (layout[key]) state[key] = layout[key];
        }
        double open = [layout[@"open"] doubleValue];
        _interactive = open == 1 && ![layout[@"closing"] boolValue];
        state[@"open"] = open > 0 && open < 1 ? @0.5 : layout[@"open"];
        NSInteger hoverIndex = [layout[@"hover"] isKindOfClass:NSNumber.class] ? [layout[@"hover"] integerValue] : -1;
        NSArray *planets = [layout[@"planets"] isKindOfClass:NSArray.class] ? layout[@"planets"] : @[];
        NSMutableArray *ids = [NSMutableArray arrayWithCapacity:planets.count];
        NSMutableArray *members = [NSMutableArray arrayWithCapacity:planets.count];
        NSDictionary *hovered = nil;
        for (NSDictionary *p in planets) {
            if (![p isKindOfClass:NSDictionary.class] || !p[@"id"]) continue;
            [ids addObject:p[@"id"]];
            if (hoverIndex >= 0 && [p[@"index"] isKindOfClass:NSNumber.class] &&
                [p[@"index"] integerValue] == hoverIndex &&
                [p[@"label_left"] isKindOfClass:NSNumber.class] &&
                [p[@"label_right"] isKindOfClass:NSNumber.class] &&
                [p[@"label_top"] isKindOfClass:NSNumber.class] &&
                [p[@"label_alpha"] isKindOfClass:NSNumber.class]) {
                hovered = @{
                    @"id": p[@"id"],
                    @"index": p[@"index"],
                    @"label_left": @(round([p[@"label_left"] doubleValue] * 2.0) / 2.0),
                    @"label_right": @(round([p[@"label_right"] doubleValue] * 2.0) / 2.0),
                    @"label_top": @(round([p[@"label_top"] doubleValue] * 2.0) / 2.0),
                    @"label_alpha": @(round([p[@"label_alpha"] doubleValue] * 50.0) / 50.0),
                };
                [members addObject:hovered];
            } else {
                [members addObject:@{@"id": p[@"id"]}];
            }
        }
        state[@"ids"] = [NSSet setWithArray:ids];
        if (hovered) state[@"hover_planet"] = hovered;
        if ([_discrete isEqual:state]) return YES;
        _discrete = state;
        NSMutableDictionary *message = layout.mutableCopy;
        message[@"planets"] = members;
        layout = message;
    } else _discrete = nil;
    if (!_gpuLabels || !_interactive) _planetHit = NO;
    _lastPush = now;
    _pending = YES;
    // Encode thread IDs as JSON data. Only the drag sampler needs WebKit's async call slot.
    __weak typeof(self) weakSelf = self;
    NSData *sent = _sent;
    NSData *data = [NSJSONSerialization dataWithJSONObject:layout options:0 error:nil];
    NSString *json = data ? [[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding] : nil;
    if (!json) { _pending = NO; return NO; }
    NSString *script = [NSString stringWithFormat:@"window.RookPresence?._onMetalLayout(%@); true", json];
    [self.webView evaluateJavaScript:script completionHandler:^(id result, NSError *error) {
        (void)result;
        MetalDust *dust = weakSelf;
        if (!dust || dust->_sent != sent) return;
        dust->_pending = NO;
        if (error) [dust fail];
    }];
    return YES;
}

- (void)setPeek:(BOOL)peek {
    if (_peek == peek) return;
    _peek = peek;
    _surface = nil;
    _origin = nil;
    _dirty = YES;
}

- (void)setSpatialDragging:(BOOL)active {
    _spatialDragging = active;
    if (!active) {
        _stage = _surface = nil;
        _origin = nil;
        _dirty = YES;
    }
}

- (void)applyStage:(NSArray *)stage {
    _stage = stage;
    _dirty = YES;
}

- (BOOL)place:(NSRect)rect scale:(CGFloat)scale top:(CGFloat)top {
    CGFloat w = NSWidth(rect), h = NSHeight(rect);
    if (!isfinite(rect.origin.x) || !isfinite(rect.origin.y)) return NO;
    if (!(w > 0 && w <= 1480 && h > 0 && h <= 960 && scale > 0 && scale <= 4 &&
          top >= 0 && top <= h && round(w * scale) >= 1 && round(h * scale) >= 1)) return NO;
    _rect = rect;
    _logicalTop = top;
    _scale = scale;
    _dirty = YES;
    return YES;
}

- (void)applySurface:(NSArray *)surface {
    if (![surface isKindOfClass:NSArray.class] || surface.count != 6) return;
    for (id n in surface) if (![n isKindOfClass:NSNumber.class] || !isfinite([n doubleValue])) return;
    NSRect rect = NSMakeRect([surface[0] doubleValue], [surface[1] doubleValue],
                             [surface[2] doubleValue], [surface[3] doubleValue]);
    CGFloat scale = self.window.backingScaleFactor;
    if (!(scale > 0 && scale <= 4)) scale = _scale > 0 ? _scale : 1;
    if (![self place:rect scale:scale top:[surface[5] doubleValue]]) return;
    _surface = surface;
    _stage = nil;
}

- (BOOL)commitSurface {
    // Grow once per tier. Pad about the requested centre so the surface never stretches the scene.
    CGFloat w = NSWidth(_rect), h = NSHeight(_rect);
    NSSize size = (_peek || _spatialDragging || w > 740 || h > 600) ? NSMakeSize(1480, 960)
                : (w > 256 || h > 200) ? NSMakeSize(740, 600) : NSMakeSize(256, 200);
    if (size.width > _tier.width) _tier = size;
    CGFloat dx = (_tier.width - w) / 2, dy = (_tier.height - h) / 2;
    NSRect frame = NSInsetRect(_rect, -dx, -dy);
    if (!_peek && !_spatialDragging) frame.origin.x = NSMidX(self.superview.bounds) - _tier.width / 2;
    frame.origin.y = NSHeight(self.superview.bounds) - NSMaxY(frame);
    _anchor = NSMakePoint(dx + (_surface ? [_surface[4] doubleValue] : _origin ? [_origin[@"x"] doubleValue] : w / 2),
                          dy + (_surface ? [_surface[5] doubleValue] : _origin ? [_origin[@"y"] doubleValue] : _logicalTop));
    _width = round(_tier.width * _scale);
    _height = round(_tier.height * _scale);
    _top = _anchor.y * _scale;
    DustLayer *layer = (DustLayer *)self.layer;
    [CATransaction begin];
    [CATransaction setDisableActions:YES];
    @try {
        layer.affineTransform = CGAffineTransformIdentity;
        if (!NSEqualRects(self.frame, frame)) self.frame = frame;
        layer.contentsScale = _scale;
        CGSize sizePx = CGSizeMake(_width, _height);
        if (!CGSizeEqualToSize(layer.drawableSize, sizePx)) layer.drawableSize = sizePx;
        if (_stage) {
            CGFloat zoom = MIN(4, MAX(0.1, [_stage[2] doubleValue]));
            CGFloat targetX = NSMidX(self.superview.bounds) + [_stage[0] doubleValue];
            CGFloat targetY = 110 + [_stage[1] doubleValue];
            CGPoint pos = layer.position, ap = layer.anchorPoint;
            CGSize lsize = layer.bounds.size;
            CGFloat lx = _anchor.x, ly = lsize.height - _anchor.y;
            CGFloat tx = targetX - pos.x - (lx - ap.x * lsize.width) * zoom;
            CGFloat ty = (NSHeight(self.superview.bounds) - targetY) - pos.y - (ly - ap.y * lsize.height) * zoom;
            layer.affineTransform = CGAffineTransformMake(zoom, 0, 0, zoom, tx, ty);
        }
        if (_surface || _origin) {
            if (![self forwardCommand:@{@"cmd": @"origin", @"x": @(_anchor.x), @"y": @(_anchor.y)}]) return NO;
            _hasOrigin = YES;
        } else if (_hasOrigin) {
            if (![self forwardCommand:@{@"cmd": @"origin"}]) return NO;
            _hasOrigin = NO;
        }
        _dirty = NO;
    } @finally { [CATransaction commit]; }
    return YES;
}

- (BOOL)planetAtPoint:(NSPoint)point {
    if (!_gpuLabels || !_interactive || self.hidden || _spatialDragging) return NO;
    CGPoint local = [self.layer convertPoint:point fromLayer:self.superview.layer];
    return rook_metal_engine_hit_test(_engine, local.x - _anchor.x, NSHeight(self.bounds) - local.y - _anchor.y) >= 0;
}

- (BOOL)configure:(NSDictionary *)config {
    CGFloat w = [config[@"width"] doubleValue], h = [config[@"height"] doubleValue];
    CGFloat scale = [config[@"scale"] doubleValue], top = [config[@"top"] doubleValue];
    if (!(scale > 0 && scale <= 4)) return NO;
    // The serialized drag reply owns both the frame and the origin. A ResizeObserver can trail it.
    if (_spatialDragging && config[@"x"] && _engine) return YES;
    if (_peek && !_spatialDragging && _surface) {
        [self applySurface:_surface];
    } else {
        CGFloat x = NSMidX(self.superview.bounds) - w / 2, y = [config[@"compact"] boolValue] ? 10 : 0;
        if (!config[@"x"] && config[@"y"]) y = [config[@"y"] doubleValue];
        if ((_peek || _spatialDragging) && config[@"x"] && config[@"y"]) {
            x = [config[@"x"] doubleValue];
            y = [config[@"y"] doubleValue];
        }
        if (![self place:NSMakeRect(x, y, w, h) scale:self.window.backingScaleFactor ?: scale top:top]) return NO;
    }
    if (!_engine) {
        id manifest = config[@"manifest"];
        NSData *json = nil;
        if (manifest && manifest != NSNull.null) {
            json = [NSJSONSerialization dataWithJSONObject:manifest options:0 error:nil];
            if (!json) return NO;
        }
        _engine = rook_metal_engine_new((__bridge void *)self.layer, json.bytes, json.length);
        if (!_engine) return NO;
        _layout = [NSMutableData dataWithLength:8192];
    }
    if (![config[@"visible"] boolValue]) {
        [self pause];
    } else if (!_clock) {
        self.hidden = NO;
        return [self startClock];
    }
    return YES;
}

- (BOOL)forwardCommand:(NSDictionary *)command {
    NSData *json = [NSJSONSerialization dataWithJSONObject:command options:0 error:nil];
    BOOL accepted = json && rook_metal_engine_command(_engine, json.bytes, json.length);
    if (!accepted) NSLog(@"Rook Metal rejected command %@", command[@"cmd"]);
    return accepted;
}

- (BOOL)uploadLabel:(NSDictionary *)command thread:(NSData *)thread {
    NSString *text = command[@"text"], *faces = command[@"font"];
    NSArray *color = command[@"color"];
    NSNumber *scaleNum = command[@"scale"], *sizeNum = command[@"size"];
    if (![text isKindOfClass:NSString.class] || !text.length || text.length > 200 ||
        ![faces isKindOfClass:NSString.class] || ![color isKindOfClass:NSArray.class] || color.count != 3 ||
        ![scaleNum isKindOfClass:NSNumber.class] || ![sizeNum isKindOfClass:NSNumber.class]) return NO;
    CGFloat scale = [scaleNum doubleValue], size = [sizeNum doubleValue];
    if (!(scale >= 1 && scale <= 4 && size > 0 && size <= 32)) return NO;
    for (id channel in color) {
        if (![channel isKindOfClass:NSNumber.class] || !([channel doubleValue] >= 0 && [channel doubleValue] <= 255)) return NO;
    }
    NSFont *font = nil;
    NSCharacterSet *trim = [NSCharacterSet characterSetWithCharactersInString:@" \"'"];
    for (NSString *face in [faces componentsSeparatedByString:@","]) {
        NSString *family = [face stringByTrimmingCharactersInSet:trim];
        if ([family isEqual:@"system-ui"]) break;
        font = [NSFontManager.sharedFontManager fontWithFamily:family traits:0 weight:8 size:size];
        if (font) break;
    }
    NSColor *ink = [NSColor colorWithSRGBRed:[color[0] doubleValue] / 255 green:[color[1] doubleValue] / 255
                                        blue:[color[2] doubleValue] / 255 alpha:1];
    NSDictionary *attributes = @{NSFontAttributeName: font ?: [NSFont systemFontOfSize:size weight:NSFontWeightSemibold],
                                 NSForegroundColorAttributeName: ink, NSKernAttributeName: @0.15};
    NSAttributedString *name = [[NSAttributedString alloc] initWithString:text attributes:attributes];
    CTLineRef line = CTLineCreateWithAttributedString((__bridge CFAttributedStringRef)name);
    if (!line) return NO;
    CGFloat ascent = 0, descent = 0;
    double width = CTLineGetTypographicBounds(line, &ascent, &descent, NULL);
    CGFloat limit = floor(512.0 / scale) - 6.0;
    if (limit < 1.0) { CFRelease(line); return NO; }
    if (width > limit) {
        NSAttributedString *dots = [[NSAttributedString alloc] initWithString:@"…" attributes:attributes];
        CTLineRef token = CTLineCreateWithAttributedString((__bridge CFAttributedStringRef)dots);
        CTLineRef shortLine = CTLineCreateTruncatedLine(line, limit, kCTLineTruncationEnd, token);
        if (token) CFRelease(token);
        CFRelease(line);
        if (!shortLine) return NO;
        line = shortLine;
        width = CTLineGetTypographicBounds(line, &ascent, &descent, NULL);
    }
    uint32_t w = MIN(512u, MAX(1u, (uint32_t)ceil((width + 6) * scale)));
    uint32_t h = MIN(128u, MAX(1u, (uint32_t)ceil((ascent + descent + 6) * scale)));
    CGColorSpaceRef space = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    if (!space) { CFRelease(line); return NO; }
    CGContextRef ctx = CGBitmapContextCreate(NULL, w, h, 8, (size_t)4 * w, space,
                                            kCGImageAlphaPremultipliedLast | kCGBitmapByteOrder32Big);
    CGColorSpaceRelease(space);
    if (!ctx) { CFRelease(line); return NO; }
    CGContextClearRect(ctx, CGRectMake(0, 0, w, h));
    CGContextScaleCTM(ctx, scale, scale);
    CGContextSetShouldAntialias(ctx, true);
    CGContextSetShouldSmoothFonts(ctx, true);
    CGContextSetTextPosition(ctx, 3, round((descent + 3) * scale) / scale);
    BOOL light = [command[@"theme"] isEqual:@"light"];
    NSColor *halo = light ? NSColor.whiteColor : [NSColor colorWithWhite:0.04 alpha:0.94];
    CGContextSetShadowWithColor(ctx, CGSizeZero, 1.4 * scale, halo.CGColor);
    CTLineDraw(line, ctx);
    CFRelease(line);
    BOOL ok = rook_metal_engine_set_label(_engine, thread.bytes, thread.length,
        CGBitmapContextGetData(ctx), (size_t)4 * w * h, w, h, scale);
    CGContextRelease(ctx);
    return ok;
}

- (BOOL)command:(NSDictionary *)command {
    if (!_engine || ![command isKindOfClass:NSDictionary.class]) return NO;
    NSString *cmd = command[@"cmd"];
    if ([cmd isEqual:@"set_label"] || [cmd isEqual:@"clear_label"]) {
        NSString *identifier = command[@"thread_id"];
        if (!_gpuLabels || ![identifier isKindOfClass:NSString.class]) return NO;
        NSData *thread = [identifier dataUsingEncoding:NSUTF8StringEncoding];
        if (!thread.length || thread.length > 800) return NO;
        if ([cmd isEqual:@"clear_label"]) return rook_metal_engine_clear_label(_engine, thread.bytes, thread.length);
        return [self uploadLabel:command thread:thread];
    }
    BOOL snapshot = [cmd isEqual:@"snapshot"];
    if ([cmd isEqual:@"origin"] || (snapshot && [command[@"origin"] isKindOfClass:NSDictionary.class])) {
        NSDictionary *origin = snapshot ? command[@"origin"] : command;
        if (origin[@"x"] || origin[@"y"]) {
            for (NSString *key in @[@"x", @"y"]) {
                if (![origin[key] isKindOfClass:NSNumber.class] || !isfinite([origin[key] doubleValue])) return NO;
            }
        } else origin = nil;
        if (snapshot) {
            // Only the display callback can translate the scene origin into the padded drawable.
            NSMutableDictionary *scene = command.mutableCopy;
            [scene removeObjectForKey:@"origin"];
            if (![self forwardCommand:scene]) return NO;
        }
        if (![_origin isEqual:origin]) {
            _origin = origin;
            _dirty = YES;
        }
        return YES;
    }
    return [self forwardCommand:command];
}

- (id)handle:(NSDictionary *)body {
    NSString *cmd = body[@"cmd"];
    if ([cmd isEqualToString:@"stop"]) {
        [self stop];
        return @YES;
    }
    if (_failed) return @NO;
    if ([cmd isEqualToString:@"configure"]) return @([self configure:body]);
    if ([cmd isEqualToString:@"hit_test"] && _engine) {
        float x = [body[@"x"] floatValue], y = [body[@"y"] floatValue];
        if (_gpuLabels && rook_metal_engine_hit_test_thread) {
            uint8_t thread[800];
            size_t len = rook_metal_engine_hit_test_thread(_engine, x, y, thread, sizeof thread);
            if (!len || len > sizeof thread) return @(-1);
            return [[NSString alloc] initWithBytes:thread length:len encoding:NSUTF8StringEncoding];
        }
        return @(rook_metal_engine_hit_test(_engine, x, y));
    }
    if ([cmd isEqualToString:@"batch"]) {
        NSArray *commands = body[@"commands"];
        if (![commands isKindOfClass:NSArray.class] || commands.count > 64) return @NO;
        BOOL accepted = YES;
        for (NSDictionary *command in commands) {
            if (![self command:command]) accepted = NO;
        }
        return @(accepted);
    }
    return @([self command:body]);
}

- (void)userContentController:(WKUserContentController *)controller
      didReceiveScriptMessage:(WKScriptMessage *)message
                 replyHandler:(void (^)(id, NSString *))reply {
    (void)controller;
    id result = @NO;
    if (message.frameInfo.mainFrame && [message.body isKindOfClass:NSDictionary.class] &&
        [message.frameInfo.request.URL.path isEqualToString:@"/presence"]) {
        id cmd = message.body[@"cmd"];
        BOOL configuring = [cmd isEqual:@"configure"];
        @try { result = [self handle:message.body]; }
        @catch (NSException *exception) { NSLog(@"Rook Metal: %@", exception.name); }
        if (result == (__bridge NSNumber *)kCFBooleanFalse && configuring) {
            _failed = YES;
            [self stop];
        }
    }
    reply(result, nil);
}
@end

static BOOL useMetal(void) {
    NSDictionary *env = NSProcessInfo.processInfo.environment;
    NSString *base = env[@"XDG_DATA_HOME"] ?: [NSHomeDirectory() stringByAppendingPathComponent:@".local/share"];
    NSString *marker = [base stringByAppendingPathComponent:@"rook/native/use-gl"];
    return ![env[@"ROOK_PARTICLES"] isEqualToString:@"gl"] && ![NSFileManager.defaultManager fileExistsAtPath:marker];
}
