#import <QuartzCore/CAMetalLayer.h>
#import <Metal/Metal.h>

extern void *rook_metal_new(void *layer);
extern bool rook_metal_frame(void *state, const void *bytes, size_t length);
extern void rook_metal_free(void *state);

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
@property(nonatomic, assign) void *renderer;
@property(nonatomic, assign) BOOL failed;
@end

@implementation MetalDust
- (CALayer *)makeBackingLayer { return [DustLayer layer]; }
- (void)dealloc {
    if (_renderer) rook_metal_free(_renderer);
}

- (void)stop {
    self.hidden = YES;
    self.failed = YES;
    if (self.renderer) rook_metal_free(self.renderer);
    self.renderer = NULL;
}

- (BOOL)drawPacket:(NSString *)encoded {
    if (self.failed || encoded.length > 310000) return NO;
    NSData *bytes = [[NSData alloc] initWithBase64EncodedString:encoded options:0];
    if (bytes.length < 12 * sizeof(float)) return NO;
    float header[12];
    [bytes getBytes:header length:sizeof(header)];
    BOOL compact = header[11] != 0;
    CGFloat w = compact ? 256 : 740, h = compact ? 200 : 480;
    if (!(header[2] > 0 && header[2] <= 4) || round(w * header[2]) != header[0] ||
        round(h * header[2]) != header[1]) return NO;
    NSRect bounds = self.superview.bounds;
    NSRect frame = NSMakeRect(NSMidX(bounds) - w / 2, NSMaxY(bounds) - h - (compact ? 10 : 0), w, h);
    if (!NSEqualRects(frame, self.frame)) self.frame = frame;
    if (!self.renderer) self.renderer = rook_metal_new((__bridge void *)self.layer);
    if (!self.renderer || !rook_metal_frame(self.renderer, bytes.bytes, bytes.length)) return NO;
    self.hidden = NO;
    return YES;
}

- (void)userContentController:(WKUserContentController *)controller
      didReceiveScriptMessage:(WKScriptMessage *)message
                 replyHandler:(void (^)(id, NSString *))reply {
    (void)controller;
    BOOL ok = NO;
    if (message.frameInfo.mainFrame && [message.body isKindOfClass:NSString.class] &&
        [message.frameInfo.request.URL.path isEqualToString:@"/presence"]) {
        @try { ok = [self drawPacket:message.body]; }
        @catch (NSException *exception) { NSLog(@"Rook Metal: %@", exception.name); }
        if (!ok) [self stop];
    }
    reply(@(ok), nil);
}
@end

static BOOL useMetal(void) {
    NSDictionary *env = NSProcessInfo.processInfo.environment;
    NSString *base = env[@"XDG_DATA_HOME"] ?: [NSHomeDirectory() stringByAppendingPathComponent:@".local/share"];
    NSString *marker = [base stringByAppendingPathComponent:@"rook/native/use-gl"];
    return ![env[@"ROOK_PARTICLES"] isEqualToString:@"gl"] && ![NSFileManager.defaultManager fileExistsAtPath:marker];
}
