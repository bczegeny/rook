#import <QuartzCore/QuartzCore.h>
#import <QuartzCore/CAMetalLayer.h>
#import <Metal/Metal.h>
#import "../../scripts/particles/rook_particles.h"
#include <math.h>
#include <string.h>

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
- (void)applySurface:(NSArray *)surface;
- (void)stop;
@end

@implementation MetalDust {
    MetalEngine *_engine;
    NSTimer *_timer;
    CFTimeInterval _lastTick, _lastPush;
    NSMutableData *_layout;
    NSData *_sent;
    NSArray *_surface;
    uint32_t _width, _height;
    float _scale, _top;
    BOOL _failed, _pending;
}

- (CALayer *)makeBackingLayer { return [DustLayer layer]; }
- (void)dealloc {
    [_timer invalidate];
    if (_engine) rook_metal_engine_free(_engine);
}

- (void)pause {
    [_timer invalidate];
    _timer = nil;
    self.hidden = YES;
}

- (void)stop {
    [self pause];
    if (_engine) rook_metal_engine_free(_engine);
    _engine = NULL;
    _sent = nil;
    _surface = nil;
    _frames = 0;
}

- (void)fail {
    _failed = YES;
    [self stop];
    [self.webView evaluateJavaScript:@"window.RookPresence?._metalFailed()" completionHandler:nil];
}

- (BOOL)tick {
    CFTimeInterval now = CACurrentMediaTime();
    float dt = fmin(0.1, fmax(0, now - _lastTick));
    _lastTick = now;
    size_t len = 0;
    if (!rook_metal_engine_tick(_engine, dt, _width, _height, _scale, _top,
                                _layout.mutableBytes, _layout.length, &len)) {
        // Rust already presented this frame. Give the next tick room for the full snapshot.
        if (len <= _layout.length || len > 1024 * 1024) return NO;
        _layout.length = len;
        return YES;
    }
    _frames++;
    if (_pending || now - _lastPush < 1.0 / 30.0) return YES;
    if (!len || len > _layout.length) return NO;
    if (_sent.length == len && !memcmp(_sent.bytes, _layout.bytes, len)) return YES;
    _sent = [NSData dataWithBytes:_layout.bytes length:len];
    NSDictionary *layout = [NSJSONSerialization JSONObjectWithData:_sent options:0 error:nil];
    if (![layout isKindOfClass:NSDictionary.class]) return NO;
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
        if (!dust) return;
        dust->_pending = NO;
        if (error && dust->_sent == sent) [dust fail];
    }];
    return YES;
}

- (void)setPeek:(BOOL)peek {
    if (_peek == peek) return;
    _peek = peek;
    _surface = nil;
    if (!peek && _engine) [self command:@{@"cmd": @"origin"}];
}

- (void)setSpatialDragging:(BOOL)active {
    _spatialDragging = active;
    if (!active) {
        [self.layer setAffineTransform:CGAffineTransformIdentity];
        _surface = nil;
        if (_engine) [self command:@{@"cmd": @"origin"}];
    }
}

- (BOOL)place:(NSRect)rect scale:(CGFloat)scale top:(CGFloat)top {
    CGFloat w = NSWidth(rect), h = NSHeight(rect);
    // A Peek surface covers the two orbit lanes and form, even on a full-screen panel.
    if ((_peek || _spatialDragging) && (w > 1480 || h > 960)) return NO;
    if (!isfinite(rect.origin.x) || !isfinite(rect.origin.y)) return NO;
    if (!(w > 0 && w <= 8192 && h > 0 && h <= 8192 && scale > 0 && scale <= 4 &&
          top >= 0 && top <= h && round(w * scale) >= 1 && round(w * scale) <= 8192 &&
          round(h * scale) >= 1 && round(h * scale) <= 8192)) return NO;
    rect.origin.y = NSHeight(self.superview.bounds) - NSMaxY(rect);
    if (!NSEqualRects(self.frame, rect)) self.frame = rect;
    DustLayer *layer = (DustLayer *)self.layer;
    _width = round(w * scale);
    _height = round(h * scale);
    _scale = scale;
    _top = top * scale;
    layer.contentsScale = scale;
    CGSize size = CGSizeMake(_width, _height);
    if (!CGSizeEqualToSize(layer.drawableSize, size)) layer.drawableSize = size;
    return YES;
}

- (void)applySurface:(NSArray *)surface {
    if (![surface isKindOfClass:NSArray.class] || surface.count != 6) return;
    for (id n in surface) if (![n isKindOfClass:NSNumber.class] || !isfinite([n doubleValue])) return;
    NSRect rect = NSMakeRect([surface[0] doubleValue], [surface[1] doubleValue],
                             [surface[2] doubleValue], [surface[3] doubleValue]);
    if (![self place:rect scale:self.window.screen.backingScaleFactor ?: self.window.backingScaleFactor
                 top:[surface[5] doubleValue]]) return;
    _surface = surface;
    if (_engine) {
        // The surface engine converts this logical origin to physical pixels once.
        [self command:@{@"cmd": @"origin", @"x": surface[4], @"y": surface[5]}];
    }
}

- (BOOL)configure:(NSDictionary *)config {
    CGFloat w = [config[@"width"] doubleValue], h = [config[@"height"] doubleValue];
    CGFloat scale = [config[@"scale"] doubleValue], top = [config[@"top"] doubleValue];
    if (!(scale > 0 && scale <= 4)) return NO;
    // The serialized drag reply owns both the frame and the origin. A ResizeObserver can trail it.
    if (_spatialDragging && config[@"x"] && _engine) return YES;
    if (_peek && !_spatialDragging && _surface && !config[@"x"]) {
        _scale = scale;
        [self applySurface:_surface];
    } else {
        CGFloat x = NSMidX(self.superview.bounds) - w / 2, y = [config[@"compact"] boolValue] ? 10 : 0;
        if (!config[@"x"] && config[@"y"]) y = [config[@"y"] doubleValue];
        if ((_peek || _spatialDragging) && config[@"x"] && config[@"y"]) {
            x = [config[@"x"] doubleValue];
            y = [config[@"y"] doubleValue];
        }
        if (![self place:NSMakeRect(x, y, w, h) scale:scale top:top]) return NO;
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
        if (_surface) [self applySurface:_surface];
    }
    if (![config[@"visible"] boolValue]) {
        [self pause];
    } else if (!_timer) {
        self.hidden = NO;
        _lastTick = CACurrentMediaTime();
        __weak typeof(self) weakSelf = self;
        _timer = [NSTimer timerWithTimeInterval:1.0 / 60.0 repeats:YES block:^(NSTimer *timer) {
            MetalDust *dust = weakSelf;
            if (!dust) { [timer invalidate]; return; }
            @try { if (![dust tick]) [dust fail]; }
            @catch (NSException *exception) {
                NSLog(@"Rook Metal: %@", exception.name);
                [dust fail];
            }
        }];
        [NSRunLoop.mainRunLoop addTimer:_timer forMode:NSRunLoopCommonModes];
    }
    return YES;
}

- (BOOL)command:(NSDictionary *)command {
    if (!_engine || ![command isKindOfClass:NSDictionary.class]) return NO;
    NSData *json = [NSJSONSerialization dataWithJSONObject:command options:0 error:nil];
    BOOL accepted = json && rook_metal_engine_command(_engine, json.bytes, json.length);
    if (!accepted) NSLog(@"Rook Metal rejected command %@", command[@"cmd"]);
    return accepted;
}

- (NSNumber *)handle:(NSDictionary *)body {
    NSString *cmd = body[@"cmd"];
    if ([cmd isEqualToString:@"stop"]) {
        [self stop];
        return @YES;
    }
    if (_failed) return @NO;
    if ([cmd isEqualToString:@"configure"]) return @([self configure:body]);
    if ([cmd isEqualToString:@"hit_test"] && _engine) {
        return @(rook_metal_engine_hit_test(_engine, [body[@"x"] floatValue], [body[@"y"] floatValue]));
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
    NSNumber *result = @NO;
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
