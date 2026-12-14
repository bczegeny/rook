#import <ApplicationServices/ApplicationServices.h>
#import <AVFoundation/AVFoundation.h>
#import <Cocoa/Cocoa.h>
#import <CoreGraphics/CoreGraphics.h>
#import <IOKit/hidsystem/IOLLEvent.h>
#import <IOKit/hidsystem/ev_keymap.h>
#import <ScreenCaptureKit/ScreenCaptureKit.h>
#import <WebKit/WebKit.h>
#include <errno.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/wait.h>

#ifdef ROOK_METAL
#import "MetalDust.h"
#endif

extern char **environ;

// A press of a modifier talk key becomes a talk only after it stays alone this long, or on a clean release.
static const double kTalkKeySettle = 0.15;
// The key armed when no valid list arrives, so zero keys are never armed.
static NSString *const kDefaultTalkKey = @"RightAlt";
// The modifier flags that make a press a shortcut, not a talk.
static const CGEventFlags kTalkModifierFlags = (kCGEventFlagMaskAlternate | kCGEventFlagMaskCommand
                                                | kCGEventFlagMaskControl | kCGEventFlagMaskShift);

// The keys a Mac can talk with, by Rook's own key names. A modifier key has its flag and one flagsChanged event per
// press and release. Its left twin sets the same flag, so the machine tracks the twin by its keycode. A function key
// has no flag and no twin (-1), and uses key down and key up. settles: waits kTalkKeySettle first.
typedef struct {
    const char *name;
    int64_t keyCode;
    int64_t leftKeyCode;
    CGEventFlags flag;
    BOOL settles;
} TalkKeySpec;

static const TalkKeySpec kTalkKeys[] = {
    {"RightAlt", 61, 58, kCGEventFlagMaskAlternate, YES},  // Right Option
    {"RightMeta", 54, 55, kCGEventFlagMaskCommand, YES},   // Right Command
    {"RightCtrl", 62, 59, kCGEventFlagMaskControl, YES},   // Right Control
    {"RightShift", 60, 56, kCGEventFlagMaskShift, YES},
    {"F13", 105, -1, 0, NO}, {"F14", 107, -1, 0, NO}, {"F15", 113, -1, 0, NO}, {"F16", 106, -1, 0, NO},
    {"F17", 64, -1, 0, NO}, {"F18", 79, -1, 0, NO}, {"F19", 80, -1, 0, NO}, {"F20", 90, -1, 0, NO},
};

static const TalkKeySpec *findTalkKey(NSString *name) {
    for (size_t i = 0; i < sizeof(kTalkKeys) / sizeof(kTalkKeys[0]); i++) {
        if ([name isEqualToString:@(kTalkKeys[i].name)]) return &kTalkKeys[i];
    }
    return NULL;
}

static void emitJSON(NSDictionary *payload) {
    NSData *data = [NSJSONSerialization dataWithJSONObject:payload options:0 error:nil];
    if (!data) return;
    NSMutableData *line = [data mutableCopy];
    [line appendBytes:"\n" length:1];
    [[NSFileHandle fileHandleWithStandardOutput] writeData:line];
}

static BOOL isJSONBool(id value) {
    return [value isKindOfClass:[NSNumber class]] && CFGetTypeID((__bridge CFTypeRef)value) == CFBooleanGetTypeID();
}

static BOOL validDimension(id value) {
    if (![value isKindOfClass:NSNumber.class] || isJSONBool(value)) return NO;
    double n = [value doubleValue];
    return n >= 1 && n <= UINT32_MAX && n == floor(n);
}

static void emitViewerEvent(NSString *action, NSDictionary *body) {
    NSMutableDictionary *event = [@{@"event": action} mutableCopy];
    if ([action isEqualToString:@"rendered"]) {
        if (![body[@"id"] isKindOfClass:NSString.class] || ![body[@"id"] length] || !isJSONBool(body[@"ok"])) return;
        event[@"id"] = body[@"id"];
        event[@"ok"] = body[@"ok"];
        for (NSString *key in @[@"said", @"error"]) {
            if (!body[key]) continue;
            if (![body[key] isKindOfClass:NSString.class]) return;
            event[key] = body[key];
        }
        if (body[@"errors"]) {
            if (![body[@"errors"] isKindOfClass:NSArray.class]) return;
            for (id error in body[@"errors"]) if (![error isKindOfClass:NSString.class]) return;
            event[@"errors"] = body[@"errors"];
        }
    } else {
        NSString *key = body[@"media_id"] ? @"media_id" : @"path";
        NSString *value = body[key];
        if (![value isKindOfClass:NSString.class] || !value.length) return;
        if (body[@"media_id"] && (value.length != 24 ||
            [value rangeOfString:@"[^A-Za-z0-9_-]" options:NSRegularExpressionSearch].location != NSNotFound)) return;
        event[key] = value;
        if ([action isEqualToString:@"shown"]) {
            if (![@[@"image", @"animation", @"video"] containsObject:body[@"kind"]]
                || !validDimension(body[@"width"]) || !validDimension(body[@"height"])) return;
            for (NSString *field in @[@"kind", @"width", @"height"]) event[field] = body[field];
        } else if (![action isEqualToString:@"open_media"]) {
            NSString *field = [action isEqualToString:@"closed"] ? @"why" : @"error";
            if (![body[field] isKindOfClass:NSString.class]) return;
            event[field] = body[field];
        }
    }
    if (event.count == body.count) emitJSON(event);
}

// Pure state machine for one macOS talk key with the chord rule. European layouts type @ and accents with Option,
// and every modifier key starts shortcuts, so a modifier press stays pending: it sends "down" only after
// kTalkKeySettle seconds alone (tick:) or on a clean release. Any other key or modifier while pending drops the
// press with no event. A function key sends "down" at once. A chord after "down" sends chord_cancel.
@interface TalkKeyMachine : NSObject
@property (nonatomic, readonly, copy) NSString *name;
@property (nonatomic, readonly) int64_t targetKeyCode;
@property (nonatomic, readonly) BOOL pending;
- (instancetype)initWithSpec:(const TalkKeySpec *)spec;
- (NSArray<NSDictionary *> *)handleEvent:(CGEventType)type
                                 keyCode:(int64_t)keyCode
                                   flags:(CGEventFlags)flags
                              autorepeat:(BOOL)autorepeat
                                      ts:(double)ts;
- (NSArray<NSDictionary *> *)tick:(double)ts;
- (NSArray<NSDictionary *> *)chord:(double)ts;
- (NSArray<NSDictionary *> *)resync:(BOOL (^)(int64_t keyCode))isDown ts:(double)ts;
@end

@implementation TalkKeyMachine {
    int64_t _leftKeyCode;
    CGEventFlags _flag;
    BOOL _settles;
    BOOL _held;
    BOOL _leftHeld;
    BOOL _chorded;
    double _downAt;
}

- (instancetype)initWithSpec:(const TalkKeySpec *)spec {
    if ((self = [super init])) {
        _name = @(spec->name);
        _targetKeyCode = spec->keyCode;
        _leftKeyCode = spec->leftKeyCode;
        _flag = spec->flag;
        _settles = spec->settles;
        _held = NO;
        _leftHeld = NO;
        _chorded = NO;
        _pending = NO;
        _downAt = 0.0;
    }
    return self;
}

- (NSDictionary *)downEvent {
    return @{@"type": @"talk_key", @"action": @"down", @"key": _name, @"ts": @(_downAt)};
}

- (NSArray<NSDictionary *> *)chord:(double)ts {
    if (!_held || _chorded) return @[];
    _chorded = YES;
    if (_pending) {
        _pending = NO;  // Typing, not talking: the press never becomes a talk.
        return @[];
    }
    return @[@{@"type": @"talk_key", @"action": @"chord_cancel", @"key": _name, @"ts": @(ts)}];
}

// After the tap was off: a key let go meanwhile ends its press. A talk already started is cancelled, a pending press
// drops silently, and a key that is still down stays held. isDown reads a key's real state.
- (NSArray<NSDictionary *> *)resync:(BOOL (^)(int64_t keyCode))isDown ts:(double)ts {
    _leftHeld = _leftKeyCode >= 0 && isDown(_leftKeyCode);
    if (!_held || isDown(_targetKeyCode)) return @[];
    BOOL talking = !_pending && !_chorded;
    _held = NO;
    _chorded = NO;
    _pending = NO;
    return talking ? @[@{@"type": @"talk_key", @"action": @"chord_cancel", @"key": _name, @"ts": @(ts)}] : @[];
}

- (NSArray<NSDictionary *> *)press:(BOOL)otherMods ts:(double)ts {
    if (_held || otherMods) return @[];
    _held = YES;
    _chorded = NO;
    _pending = _settles;
    _downAt = ts;
    return _settles ? @[] : @[[self downEvent]];
}

- (NSArray<NSDictionary *> *)releaseAt:(double)ts {
    if (!_held) return @[];
    BOOL wasChorded = _chorded, wasPending = _pending;
    double elapsed = MAX(0.0, ts - _downAt);
    _held = NO;
    _chorded = NO;
    _pending = NO;
    if (wasChorded) return @[];
    NSDictionary *up = @{@"type": @"talk_key", @"action": @"up", @"key": _name, @"held": @(elapsed), @"ts": @(ts)};
    return wasPending ? @[[self downEvent], up] : @[up];
}

- (NSArray<NSDictionary *> *)handleEvent:(CGEventType)type
                                 keyCode:(int64_t)keyCode
                                   flags:(CGEventFlags)flags
                              autorepeat:(BOOL)autorepeat
                                      ts:(double)ts {
    if (type == kCGEventFlagsChanged) {
        if (keyCode == _leftKeyCode) _leftHeld = !_leftHeld;  // The left twin's press or release.
        if ((flags & _flag) == 0) _leftHeld = NO;  // Neither twin is down.
    }
    if (keyCode != _targetKeyCode) {  // Another key down or another modifier: a chord. A key up changes nothing.
        return (type == kCGEventFlagsChanged || type == kCGEventKeyDown) ? [self chord:ts] : @[];
    }
    BOOL otherMods = (flags & kTalkModifierFlags & ~_flag) != 0 || _leftHeld;
    if (_flag != 0) {  // A modifier key: one flagsChanged event per press and per release.
        if (type != kCGEventFlagsChanged) return @[];
        if (_held) return [self releaseAt:ts];  // A held twin keeps the flag set, so the flag cannot show a release.
        return (flags & _flag) != 0 ? [self press:otherMods ts:ts] : @[];
    }
    if (type == kCGEventKeyDown) {  // A function key. A held key repeats its key down, which changes nothing.
        return autorepeat ? @[] : [self press:otherMods ts:ts];
    }
    return type == kCGEventKeyUp ? [self releaseAt:ts] : @[];
}

- (NSArray<NSDictionary *> *)tick:(double)ts {
    // A stale tick from an earlier press is too early for this one, so it sends nothing.
    if (!_held || !_pending || ts - _downAt < kTalkKeySettle - 0.01) return @[];
    _pending = NO;
    return @[[self downEvent]];
}

@end

// One TalkKeyMachine per armed key, and the listen-only event tap that feeds them.
@interface EventTapHost : NSObject
@property (nonatomic, readonly, copy) NSArray<TalkKeyMachine *> *machines;
- (void)armKeys:(id)keys ts:(double)ts isDown:(BOOL (^)(int64_t keyCode))isDown;
- (NSArray<NSDictionary *> *)handleEvent:(CGEventType)type
                                 keyCode:(int64_t)keyCode
                                   flags:(CGEventFlags)flags
                              autorepeat:(BOOL)autorepeat
                                      ts:(double)ts;
- (NSArray<NSDictionary *> *)tick:(double)ts;
- (NSArray<NSDictionary *> *)resync:(BOOL (^)(int64_t keyCode))isDown ts:(double)ts;
- (BOOL)pendingKey:(int64_t)keyCode;
- (void)reenable;
- (BOOL)startIfAuthorized;
@end

// Talk keys from a comma list, such as the --talk-keys argument. Empty names are dropped.
static NSArray<NSString *> *talkKeyList(NSString *text) {
    NSMutableArray<NSString *> *names = [NSMutableArray array];
    for (NSString *part in [text componentsSeparatedByString:@","]) {
        NSString *name = [part stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceCharacterSet]];
        if (name.length > 0) [names addObject:name];
    }
    return names;
}

// Stand-in event source mode: tests the talk keys from stdin JSON lines with zero CoreGraphics or AppKit calls.
// A {"event": "talk_keys", "keys": [...]} line arms keys, as Rook's own line does. Event lines name the modifiers
// held after the event in "down", such as ["Option", "Shift"]. A {"event": "reenabled", "keysDown": [...]} line
// stands in for macOS turning the tap back on, with the keycodes that are really down then. A talk_keys line may
// carry "keysDown" too, for the keys already down when a new key is armed.
static int runKeyTestMode(NSString *talkKeys) {
    EventTapHost *host = [[EventTapHost alloc] init];
    if (talkKeys) [host armKeys:talkKeyList(talkKeys) ts:0.0 isDown:nil];
    NSDictionary<NSString *, NSNumber *> *modifierFlags = @{
        @"Option": @(kCGEventFlagMaskAlternate), @"Command": @(kCGEventFlagMaskCommand),
        @"Control": @(kCGEventFlagMaskControl), @"Shift": @(kCGEventFlagMaskShift)};
    char *buf = NULL;
    size_t cap = 0;
    ssize_t got;
    while ((got = getline(&buf, &cap, stdin)) > 0) {
        @autoreleasepool {
            NSData *data = [NSData dataWithBytes:buf length:(NSUInteger)got];
            id obj = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
            if (![obj isKindOfClass:[NSDictionary class]]) continue;
            NSDictionary *dict = (NSDictionary *)obj;
            NSString *event = [dict[@"event"] isKindOfClass:[NSString class]] ? dict[@"event"] : @"";
            int64_t keyCode = [dict[@"keyCode"] respondsToSelector:@selector(longLongValue)]
                ? [dict[@"keyCode"] longLongValue] : 0;
            double ts = [dict[@"ts"] respondsToSelector:@selector(doubleValue)]
                ? [dict[@"ts"] doubleValue] : 0.0;
            BOOL autorepeat = [dict[@"autorepeat"] respondsToSelector:@selector(boolValue)]
                ? [dict[@"autorepeat"] boolValue] : NO;
            CGEventFlags flags = 0;
            if ([dict[@"down"] isKindOfClass:[NSArray class]]) {
                for (id name in dict[@"down"]) {
                    if ([name isKindOfClass:[NSString class]]) flags |= modifierFlags[name].unsignedLongLongValue;
                }
            }
            NSArray *keysDown = [dict[@"keysDown"] isKindOfClass:[NSArray class]] ? dict[@"keysDown"] : @[];
            NSArray<NSDictionary *> *out = @[];
            if ([event isEqualToString:@"talk_keys"]) {
                [host armKeys:dict[@"keys"] ts:ts
                       isDown:^BOOL(int64_t code) { return [keysDown containsObject:@(code)]; }];
            } else if ([event isEqualToString:@"flags"]) {
                out = [host handleEvent:kCGEventFlagsChanged keyCode:keyCode flags:flags autorepeat:NO ts:ts];
            } else if ([event isEqualToString:@"keyDown"]) {
                out = [host handleEvent:kCGEventKeyDown keyCode:keyCode flags:flags autorepeat:autorepeat ts:ts];
            } else if ([event isEqualToString:@"keyUp"]) {
                out = [host handleEvent:kCGEventKeyUp keyCode:keyCode flags:flags autorepeat:NO ts:ts];
            } else if ([event isEqualToString:@"tick"]) {
                out = [host tick:ts];
            } else if ([event isEqualToString:@"reenabled"]) {
                out = [host resync:^BOOL(int64_t code) { return [keysDown containsObject:@(code)]; } ts:ts];
            }
            for (NSDictionary *item in out) {
                emitJSON(item);
            }
        }
    }
    free(buf);
    return 0;
}

// A key's real state, as the live tap reads it.
static BOOL realKeyDown(int64_t code) {
    return CGEventSourceKeyState(kCGEventSourceStateCombinedSessionState, (CGKeyCode)code);
}

static CGEventRef eventTapCallback(CGEventTapProxy proxy, CGEventType type, CGEventRef event, void *userInfo) {
    (void)proxy;
    if (!userInfo) return event;
    EventTapHost *host = (__bridge EventTapHost *)userInfo;
    if (type == kCGEventTapDisabledByTimeout || type == kCGEventTapDisabledByUserInput) {
        [host reenable];  // macOS switched the tap off; without this the keys stay deaf until a restart.
        // A release while the tap was off never arrived, so read each held key's real state.
        NSArray<NSDictionary *> *lost = [host resync:^BOOL(int64_t code) { return realKeyDown(code); }
                                                  ts:[[NSProcessInfo processInfo] systemUptime]];
        for (NSDictionary *item in lost) {
            emitJSON(item);
        }
        return event;
    }
    int64_t keyCode = CGEventGetIntegerValueField(event, kCGKeyboardEventKeycode);
    BOOL autorepeat = type == kCGEventKeyDown && CGEventGetIntegerValueField(event, kCGKeyboardEventAutorepeat) != 0;
    double ts = [[NSProcessInfo processInfo] systemUptime];
    for (NSDictionary *item in [host handleEvent:type keyCode:keyCode flags:CGEventGetFlags(event)
                                      autorepeat:autorepeat ts:ts]) {
        emitJSON(item);
    }
    if (type == kCGEventFlagsChanged && [host pendingKey:keyCode]) {
        __weak EventTapHost *weakHost = host;
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(kTalkKeySettle * NSEC_PER_SEC)),
                       dispatch_get_main_queue(), ^{
            for (NSDictionary *item in [weakHost tick:[[NSProcessInfo processInfo] systemUptime]]) {
                emitJSON(item);
            }
        });
    }
    return event;
}

@implementation EventTapHost {
    CFMachPortRef _tap;
    CFRunLoopSourceRef _source;
}

- (instancetype)init {
    if ((self = [super init])) {
        _machines = @[[[TalkKeyMachine alloc] initWithSpec:findTalkKey(kDefaultTalkKey)]];
    }
    return self;
}

- (NSArray<NSString *> *)keyNames {
    return [_machines valueForKey:@"name"];
}

// Arm a list of key names, keeping the machine of a key that stays armed. A key dropped while down ends its press
// as a chord does. A new machine reads its left twin's state from isDown, else from the real keys once the tap
// runs. A bad list keeps the old keys and says why. Call it on the main queue: the tap reads the machines there.
- (void)armKeys:(id)keys ts:(double)ts isDown:(BOOL (^)(int64_t keyCode))isDown {
    if (!isDown && _tap) isDown = ^BOOL(int64_t code) { return realKeyDown(code); };
    NSString *why = nil;
    NSMutableArray<TalkKeyMachine *> *next = [NSMutableArray array];
    if (![keys isKindOfClass:[NSArray class]] || [(NSArray *)keys count] == 0) {
        why = @"No talk keys were given.";
    } else {
        for (id name in (NSArray *)keys) {
            const TalkKeySpec *spec = [name isKindOfClass:[NSString class]] ? findTalkKey(name) : NULL;
            if (!spec) {
                why = [NSString stringWithFormat:@"%@ is not a talk key on a Mac.", name];
                break;
            }
            if ([[next valueForKey:@"name"] containsObject:name]) continue;
            TalkKeyMachine *kept = nil;
            for (TalkKeyMachine *machine in _machines) {
                if ([machine.name isEqualToString:name]) kept = machine;
            }
            if (!kept) {
                kept = [[TalkKeyMachine alloc] initWithSpec:spec];
                if (isDown) [kept resync:isDown ts:ts];  // A left twin already down counts from the start.
            }
            [next addObject:kept];
        }
    }
    if (why) {
        emitJSON(@{@"type": @"talk_keys_refused", @"keys": [self keyNames],
                   @"reason": [NSString stringWithFormat:@"%@ The talk keys stay %@.", why,
                               [[self keyNames] componentsJoinedByString:@", "]]});
        return;
    }
    for (TalkKeyMachine *machine in _machines) {
        if ([next containsObject:machine]) continue;
        for (NSDictionary *item in [machine chord:ts]) {
            emitJSON(item);
        }
    }
    _machines = [next copy];
    emitJSON(@{@"type": @"talk_keys_armed", @"keys": [self keyNames]});
}

- (NSArray<NSDictionary *> *)handleEvent:(CGEventType)type
                                 keyCode:(int64_t)keyCode
                                   flags:(CGEventFlags)flags
                              autorepeat:(BOOL)autorepeat
                                      ts:(double)ts {
    NSMutableArray<NSDictionary *> *out = [NSMutableArray array];
    for (TalkKeyMachine *machine in _machines) {
        [out addObjectsFromArray:[machine handleEvent:type keyCode:keyCode flags:flags autorepeat:autorepeat ts:ts]];
    }
    return out;
}

- (NSArray<NSDictionary *> *)tick:(double)ts {
    NSMutableArray<NSDictionary *> *out = [NSMutableArray array];
    for (TalkKeyMachine *machine in _machines) {
        [out addObjectsFromArray:[machine tick:ts]];
    }
    return out;
}

- (NSArray<NSDictionary *> *)resync:(BOOL (^)(int64_t keyCode))isDown ts:(double)ts {
    NSMutableArray<NSDictionary *> *out = [NSMutableArray array];
    for (TalkKeyMachine *machine in _machines) {
        [out addObjectsFromArray:[machine resync:isDown ts:ts]];
    }
    return out;
}

- (BOOL)pendingKey:(int64_t)keyCode {
    for (TalkKeyMachine *machine in _machines) {
        if (machine.pending && machine.targetKeyCode == keyCode) return YES;
    }
    return NO;
}

- (void)reenable {
    if (_tap) CGEventTapEnable(_tap, true);
}

- (BOOL)startIfAuthorized {
    // Read-only preflight check; never opens a permission dialog.
    if (!CGPreflightListenEventAccess()) {
        emitJSON(@{@"type": @"keys_unavailable",
                   @"reason": @"Input Monitoring permission is not granted for Rook.app."});
        return NO;
    }
    CGEventMask mask = CGEventMaskBit(kCGEventFlagsChanged) | CGEventMaskBit(kCGEventKeyDown)
        | CGEventMaskBit(kCGEventKeyUp);
    _tap = CGEventTapCreate(kCGSessionEventTap, kCGHeadInsertEventTap, kCGEventTapOptionListenOnly,
                            mask, eventTapCallback, (__bridge void *)self);
    if (!_tap) {
        emitJSON(@{@"type": @"keys_unavailable", @"reason": @"Could not create listen-only event tap."});
        return NO;
    }
    _source = CFMachPortCreateRunLoopSource(kCFAllocatorDefault, _tap, 0);
    CFRunLoopAddSource(CFRunLoopGetMain(), _source, kCFRunLoopCommonModes);
    CGEventTapEnable(_tap, true);
    // A left twin already down when the tap starts counts from the start. No key is held yet, so nothing is sent.
    [self resync:^BOOL(int64_t code) { return realKeyDown(code); } ts:[[NSProcessInfo processInfo] systemUptime]];
    emitJSON(@{@"type": @"keys_ready", @"keys": [self keyNames]});
    return YES;
}

- (void)dealloc {
    if (_source) CFRelease(_source);
    if (_tap) CFRelease(_tap);
}

@end

// The panel moves to the screen that holds the front window once focus has stayed there this long, as on Linux
// (FOLLOW_SETTLE_MS and FOLLOW_REST_MS in desktop/overlay.py): kFollowSettle in a turn, kFollowRest at rest.
static const double kFollowSettle = 0.6;
static const double kFollowRest = 2.5;
// A check once a second catches a move no app switch reports, as Linux's _check_focus does once a second.
static const double kFollowCheck = 1.0;
static const double kReturnSeconds = 4.0;
// The last-answer panel, with the Linux panel's numbers (TERM_W, TERM_SHARE, TERM_MARGIN in desktop/overlay.py). The
// page draws it from kAnswerTop down, where the captions start, so the open window grows to hold it.
static const CGFloat kAnswerTop = 228.0;
static const CGFloat kAnswerWidth = 900.0;
static const CGFloat kAnswerShare = 0.7;
static const CGFloat kAnswerMargin = 16.0;

// An app's visible normal-layer windows, front to back, so the first is its front window. An invisible or tiny
// helper window is skipped. Rook's panel floats above layer 0, so it never matches.
static NSArray<NSDictionary *> *appWindows(pid_t pid) {
    NSArray *infos = CFBridgingRelease(CGWindowListCopyWindowInfo(
        kCGWindowListOptionOnScreenOnly | kCGWindowListExcludeDesktopElements, kCGNullWindowID));
    NSMutableArray<NSDictionary *> *windows = [NSMutableArray array];
    for (NSDictionary *info in infos) {
        if ([info[(__bridge NSString *)kCGWindowOwnerPID] intValue] != pid
            || [info[(__bridge NSString *)kCGWindowLayer] intValue] != 0
            || [info[(__bridge NSString *)kCGWindowAlpha] doubleValue] <= 0) continue;
        id boundsInfo = info[(__bridge NSString *)kCGWindowBounds];
        CGRect bounds = CGRectZero;
        if (![boundsInfo isKindOfClass:[NSDictionary class]]
            || !CGRectMakeWithDictionaryRepresentation((__bridge CFDictionaryRef)boundsInfo, &bounds)
            || bounds.size.width <= 1 || bounds.size.height <= 1) continue;
        [windows addObject:info];
    }
    return windows;
}

@interface FirstMouseView : NSView
@end

@implementation FirstMouseView
- (BOOL)acceptsFirstMouse:(NSEvent *)event { (void)event; return YES; }
@end

@interface PresenceWebView : WKWebView
@end

@implementation PresenceWebView
- (BOOL)acceptsFirstMouse:(NSEvent *)event { (void)event; return YES; }
- (BOOL)mouseDownCanMoveWindow { return NO; }
@end

@interface PresencePanel : NSPanel
@property (nonatomic, assign) BOOL takesKeys;  // The answer panel and permission questions can take the keyboard.
@property (nonatomic, weak) NSView *focusView; // The WKWebView that should become first responder when key.
@end

@implementation PresencePanel
- (BOOL)canBecomeKeyWindow { return self.takesKeys; }
- (BOOL)canBecomeMainWindow { return NO; }

// If a key-taking panel is not key yet when clicked (for example after focus moved elsewhere), make it key before
// AppKit handles the click so the first click reaches the button instead of only focusing the panel.
- (void)sendEvent:(NSEvent *)event {
    if (self.takesKeys && !self.isKeyWindow
        && (event.type == NSEventTypeLeftMouseDown || event.type == NSEventTypeRightMouseDown)) {
        [self makeKeyWindow];
        if (self.focusView && self.firstResponder != self.focusView) {
            [self makeFirstResponder:self.focusView];
        }
    }
    [super sendEvent:event];
}

// An accessory app has no Edit menu, so with the answer panel open Cmd+X, Cmd+V, Cmd+Z and Shift+Cmd+Z go to the page
// here, for its typing box. Cmd+C and Cmd+A stay with the page (presence-host.js).
- (BOOL)performKeyEquivalent:(NSEvent *)event {
    NSEventModifierFlags mods = event.modifierFlags
        & (NSEventModifierFlagCommand | NSEventModifierFlagShift | NSEventModifierFlagOption | NSEventModifierFlagControl);
    NSString *key = event.charactersIgnoringModifiers.lowercaseString;
    SEL action = NULL;
    if (mods == NSEventModifierFlagCommand) {
        action = [key isEqualToString:@"x"] ? @selector(cut:) : [key isEqualToString:@"v"] ? @selector(paste:)
            : [key isEqualToString:@"z"] ? @selector(undo:) : NULL;
    } else if (mods == (NSEventModifierFlagCommand | NSEventModifierFlagShift) && [key isEqualToString:@"z"]) {
        action = @selector(redo:);
    }
    if (self.takesKeys && action && [NSApp sendAction:action to:nil from:self]) return YES;
    return [super performKeyEquivalent:event];
}
@end

@interface PanelScriptProxy : NSObject <WKScriptMessageHandler>
@property (nonatomic, weak) id<WKScriptMessageHandler> target;
@end

@implementation PanelScriptProxy
- (void)userContentController:(WKUserContentController *)controller didReceiveScriptMessage:(WKScriptMessage *)message {
    [self.target userContentController:controller didReceiveScriptMessage:message];
}
@end

@interface AppDelegate : NSObject <NSApplicationDelegate, WKNavigationDelegate, WKScriptMessageHandler>
@property (nonatomic, copy) NSString *urlString;
@property (nonatomic, assign) CGFloat width;
@property (nonatomic, assign) CGFloat height;
@property (nonatomic, assign) BOOL enableKeys;
@property (nonatomic, copy) NSString *talkKeys;
@property (nonatomic, strong) NSNumber *smokeSeconds;
@property (nonatomic, copy) NSString *token;
@property (nonatomic, strong) PresencePanel *panel;
@property (nonatomic, strong) WKWebView *webView;
#ifdef ROOK_METAL
@property (nonatomic, strong) MetalDust *dust;
#endif
@property (nonatomic, strong) EventTapHost *eventTap;
@property (nonatomic, assign) BOOL finishedLoad;
@property (nonatomic, copy) NSString *allowedScheme;
@property (nonatomic, copy) NSString *allowedHost;
@property (nonatomic, strong) NSNumber *allowedPort;
@property (nonatomic, assign) BOOL atRest;
@property (nonatomic, assign) BOOL panelOpen;
@property (nonatomic, strong) id outsideMonitor;
@property (nonatomic, assign) NSPoint dragOffset;
@property (nonatomic, assign) BOOL dragging;
@property (nonatomic, strong) NSTimer *returnTimer;
@property (nonatomic, strong) NSTimer *motionTimer;
@property (nonatomic, assign) BOOL dockOpen;
@property (nonatomic, strong) NSNumber *dockDisplay;
@property (nonatomic, copy) NSDictionary *dockCommand;
@property (nonatomic, copy) NSArray<NSValue *> *hitRects;  // Where the page takes the pointer, in page points.
@property (nonatomic, strong) NSTimer *followTimer;
@property (nonatomic, strong) NSScreen *followTarget;
// The page's least window size, for the orbits round the loop (presence-host.js): 0 for none.
@property (nonatomic, assign) CGFloat minWidth;
@property (nonatomic, assign) CGFloat minHeight;
// Held while Rook runs, so App Nap never slows the page's frames while another app is in front. The Mac may still sleep.
@property (nonatomic, strong) id<NSObject> activityToken;
@end

static BOOL isLoopbackURL(NSURL *url) {
    if (!url) return NO;
    NSString *scheme = url.scheme.lowercaseString;
    NSString *host = url.host.lowercaseString;
    if (!([scheme isEqualToString:@"http"] || [scheme isEqualToString:@"https"])) return NO;
    return [host isEqualToString:@"127.0.0.1"] || [host isEqualToString:@"localhost"];
}

@implementation AppDelegate

- (void)applicationDidFinishLaunching:(NSNotification *)notification {
    (void)notification;
    [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory];
    self.activityToken = [[NSProcessInfo processInfo]
        beginActivityWithOptions:(NSActivityUserInitiatedAllowingIdleSystemSleep | NSActivityLatencyCritical)
                          reason:@"Keep Rook presence rendering at display refresh rate"];

    NSRect frame = [self panelFrameOn:NSScreen.mainScreen];

    PresencePanel *panel = [[PresencePanel alloc]
                            initWithContentRect:frame
                            styleMask:(NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel)
                            backing:NSBackingStoreBuffered
                            defer:NO];
    panel.level = NSFloatingWindowLevel;
    panel.opaque = NO;
    panel.backgroundColor = [NSColor clearColor];
    panel.hasShadow = NO;
    panel.animationBehavior = NSWindowAnimationBehaviorNone;  // A resize for the orbits or the answer lands at once.
    panel.ignoresMouseEvents = YES;
    panel.acceptsMouseMovedEvents = YES;
    panel.hidesOnDeactivate = NO;
    panel.collectionBehavior = (NSWindowCollectionBehaviorCanJoinAllSpaces
                                | NSWindowCollectionBehaviorFullScreenAuxiliary
                                | NSWindowCollectionBehaviorStationary
                                | NSWindowCollectionBehaviorIgnoresCycle);

    WKWebViewConfiguration *config = [[WKWebViewConfiguration alloc] init];
    config.websiteDataStore = [WKWebsiteDataStore nonPersistentDataStore];
    PanelScriptProxy *scriptProxy = [[PanelScriptProxy alloc] init];
    scriptProxy.target = self;
    [config.userContentController addScriptMessageHandler:scriptProxy name:@"rookPanel"];
#ifdef ROOK_METAL
    if (useMetal()) {
        self.dust = [[MetalDust alloc] initWithFrame:NSZeroRect];
        self.dust.wantsLayer = YES;
        self.dust.hidden = YES;
        self.dust.autoresizingMask = NSViewMinXMargin | NSViewMaxXMargin | NSViewMinYMargin;
        if (self.smokeSeconds) {
            DustLayer *layer = (DustLayer *)self.dust.layer;
            layer.samples = [NSMutableArray array];
            layer.callbacks = [NSMutableArray array];
        }
        [config.userContentController addScriptMessageHandlerWithReply:self.dust
                                                          contentWorld:WKContentWorld.pageWorld name:@"rookMetalEngine"];
    }
#endif
    WKWebView *webView = [[PresenceWebView alloc] initWithFrame:NSMakeRect(0, 0, frame.size.width, frame.size.height)
                                                  configuration:config];
    [webView addTrackingArea:[[NSTrackingArea alloc] initWithRect:NSZeroRect
        options:(NSTrackingActiveAlways | NSTrackingMouseMoved | NSTrackingMouseEnteredAndExited | NSTrackingInVisibleRect)
        owner:webView userInfo:nil]];
    webView.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
    webView.navigationDelegate = self;
    [webView setValue:@NO forKey:@"drawsBackground"];

#ifdef ROOK_METAL
    if (self.dust) {
        self.dust.webView = webView;
        NSView *stack = [[FirstMouseView alloc] initWithFrame:webView.frame];
        stack.wantsLayer = YES;
        [stack addSubview:self.dust];
        [stack addSubview:webView];
        panel.contentView = stack;
    } else
#endif
    {
        panel.contentView = webView;
    }
    panel.focusView = webView;
    [panel orderFrontRegardless];
    self.panel = panel;
    self.webView = webView;
    [NSNotificationCenter.defaultCenter addObserver:self selector:@selector(screensChanged:)
        name:NSApplicationDidChangeScreenParametersNotification object:nil];

    [self loadPresenceInto:webView];

    // Follow the active screen: on each app switch, and once a second for a window that moves to another screen.
    self.atRest = YES;
    __weak typeof(self) weakFollower = self;
    [NSWorkspace.sharedWorkspace.notificationCenter addObserverForName:NSWorkspaceDidActivateApplicationNotification
                                                                object:nil
                                                                 queue:NSOperationQueue.mainQueue
                                                            usingBlock:^(NSNotification *note) {
        (void)note;
        [weakFollower followActiveScreen];
    }];
    [NSTimer scheduledTimerWithTimeInterval:kFollowCheck repeats:YES block:^(NSTimer *timer) {
        (void)timer;
        [weakFollower followActiveScreen];
    }];
    // Take the pointer only over the boxes the page reports, so the rest of the screen stays clickable.
    [NSTimer scheduledTimerWithTimeInterval:0.03 repeats:YES block:^(NSTimer *timer) {
        (void)timer;
        [weakFollower updateMouseHitTest];
    }];

    if (self.enableKeys) {
        EventTapHost *tap = [[EventTapHost alloc] init];
        if (self.talkKeys) {
            [tap armKeys:talkKeyList(self.talkKeys) ts:[[NSProcessInfo processInfo] systemUptime] isDown:nil];
        }
        [tap startIfAuthorized];
        self.eventTap = tap;
    }

    [self startStdinReader];

    if (self.smokeSeconds != nil) {
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(self.smokeSeconds.doubleValue * NSEC_PER_SEC)),
                       dispatch_get_main_queue(), ^{
            [self emitSmokeAndExit];
        });
    }
}

- (void)applicationWillTerminate:(NSNotification *)notification {
    (void)notification;
    [self watchOutsideClicks:NO];
    [self cancelMotion];
#ifdef ROOK_METAL
    [self.dust stop];
#endif
    if (self.activityToken) {
        [[NSProcessInfo processInfo] endActivity:self.activityToken];
        self.activityToken = nil;
    }
}

- (void)dealloc {
    if (_outsideMonitor) [NSEvent removeMonitor:_outsideMonitor];
}

- (void)watchOutsideClicks:(BOOL)watch {
    if (!watch && self.outsideMonitor) {
        [NSEvent removeMonitor:self.outsideMonitor];
        self.outsideMonitor = nil;
    } else if (watch && !self.outsideMonitor) {
        __weak typeof(self) weakSelf = self;
        // AppKit delivers global events on the main thread, only for clicks sent to other apps.
        self.outsideMonitor = [NSEvent addGlobalMonitorForEventsMatchingMask:(NSEventMaskLeftMouseDown | NSEventMaskRightMouseDown)
            handler:^(NSEvent *event) {
                (void)event;
                [weakSelf.webView evaluateJavaScript:@"window.rookPresenceHost?.closeAnswer()" completionHandler:nil];
            }];
    }
}

// Top centre of the screen, as Rook sits on Linux: the middle of the whole screen, so a side Dock does not push it
// off-centre, and below the menu bar. Whole points, so the panel stays sharp on a 1x screen.
- (NSRect)panelFrameOn:(NSScreen *)screen {
    NSRect screenFrame = screen ? screen.visibleFrame : NSMakeRect(0, 0, 1280, 800);
    NSRect fullFrame = screen ? screen.frame : screenFrame;
    CGFloat w = self.width, h = self.height;
    if (self.panelOpen) {  // Room for the answer panel: 900 wide at most, 70% of the screen high, 16 inside it.
        w = MAX(w, MIN(kAnswerWidth + 2 * kAnswerMargin, screenFrame.size.width));
        CGFloat cap = MIN(kAnswerShare * screenFrame.size.height, screenFrame.size.height - 2 * kAnswerMargin);
        h = MAX(h, MIN(kAnswerTop + cap + kAnswerMargin, screenFrame.size.height - 24));
    }
    // Room the page asks for: the orbits round the loop. The top stays put, so the window grows down and out.
    w = MAX(w, MIN(self.minWidth, screenFrame.size.width));
    h = MAX(h, MIN(self.minHeight, screenFrame.size.height - 24));
    w = MIN(w, NSWidth(screenFrame));
    h = MIN(h, NSHeight(screenFrame));
    CGFloat homeX = MAX(NSMinX(screenFrame), MIN(round(NSMidX(fullFrame) - w / 2), NSMaxX(screenFrame) - w));
    CGFloat homeY = MAX(NSMinY(screenFrame), round(NSMaxY(screenFrame) - h - 24));
    CGFloat x = MAX(NSMinX(screenFrame), MIN(homeX + self.dragOffset.x, NSMaxX(screenFrame) - w));
    CGFloat y = MAX(NSMinY(screenFrame), MIN(homeY + self.dragOffset.y, NSMaxY(screenFrame) - h));
    if (self.dragging || self.returnTimer) self.dragOffset = NSMakePoint(x - homeX, y - homeY);
    return NSMakeRect(x, y, w, h);
}

- (void)cancelMotion {
    [self.followTimer invalidate];
    self.followTimer = nil;
    [self.returnTimer invalidate];
    self.returnTimer = nil;
    [self.motionTimer invalidate];
    self.motionTimer = nil;
    self.dragging = NO;
    self.dragOffset = NSZeroPoint;
}

- (void)moveOn:(NSScreen *)screen to:(NSRect)target seconds:(double)seconds {
    NSRect start = self.panel.frame;
    if (seconds <= 0 || NSWorkspace.sharedWorkspace.accessibilityDisplayShouldReduceMotion || NSEqualRects(start, target)) {
        [self.panel setFrame:target display:YES];
        return;
    }
    double began = NSProcessInfo.processInfo.systemUptime;
    __weak typeof(self) weakSelf = self;
    self.motionTimer = [NSTimer scheduledTimerWithTimeInterval:1.0 / 60 repeats:YES block:^(NSTimer *timer) {
        AppDelegate *app = weakSelf;
        double t = (NSProcessInfo.processInfo.systemUptime - began) / seconds;
        // The page may change its minimum size while the overlay returns.
        NSRect end = app.dockOpen ? target : [app panelFrameOn:screen];
        if (!app || t >= 1) {
            [timer invalidate];
            app.motionTimer = nil;
            [app.panel setFrame:end display:YES];
            return;
        }
        CGFloat mix = t * t * (3 - 2 * t);
        NSRect frame = NSMakeRect(NSMinX(start) + mix * (NSMinX(end) - NSMinX(start)),
                                  NSMinY(start) + mix * (NSMinY(end) - NSMinY(start)),
                                  NSWidth(start) + mix * (NSWidth(end) - NSWidth(start)),
                                  NSHeight(start) + mix * (NSHeight(end) - NSHeight(start)));
        [app.panel setFrame:NSIntegralRect(frame) display:YES];
    }];
}

- (void)applyDock:(NSDictionary *)command screen:(NSScreen *)screen seconds:(double)seconds {
    [self cancelMotion];
    self.dockCommand = command;
    self.dockOpen = [command[@"open"] boolValue] && screen != nil;
    self.dockDisplay = self.dockOpen ? screen.deviceDescription[@"NSScreenNumber"] : nil;
    [self watchOutsideClicks:self.panelOpen && !self.dockOpen];
    NSRect area = screen.visibleFrame;
    NSInteger requested = [command[@"width"] isKindOfClass:NSNumber.class] ? [command[@"width"] integerValue] : 360;
    NSInteger width = MAX(1, MIN(MAX(280, MIN(480, requested)), (NSInteger)(NSWidth(area) * 0.30)));
    NSRect target = self.dockOpen ? NSMakeRect(NSMaxX(area) - width, NSMinY(area), width, NSHeight(area))
                                  : [self panelFrameOn:screen];
    [self moveOn:screen to:target seconds:seconds];
    NSDictionary *state = @{@"event": @"panel_applied", @"revision": command[@"revision"], @"open": @(self.dockOpen),
                            @"width": @(width), @"monitor": screen.localizedName ?: @"", @"demo": command[@"demo"]};
    NSData *data = [NSJSONSerialization dataWithJSONObject:state options:0 error:nil];
    NSString *js = [NSString stringWithFormat:@"window.rookPresenceHost?.setPanelDock(%@)",
                    [[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding]];
    [self.webView evaluateJavaScript:js completionHandler:nil];
    emitJSON(state);
}

- (void)screensChanged:(NSNotification *)notification {
    (void)notification;
    if (!self.dockOpen) {
        BOOL onLiveScreen = self.panel.screen && [NSScreen.screens containsObject:self.panel.screen];
        if (!onLiveScreen || self.dragging || self.returnTimer || self.motionTimer) {
            [self cancelMotion];
            NSScreen *target = onLiveScreen ? self.panel.screen : NSScreen.mainScreen;
            if (target) [self.panel setFrame:[self panelFrameOn:target] display:YES];
        }
        return;
    }
    for (NSScreen *screen in NSScreen.screens) {
        if ([screen.deviceDescription[@"NSScreenNumber"] isEqual:self.dockDisplay]) {
            [self applyDock:self.dockCommand screen:screen seconds:0];
            return;
        }
    }
    NSMutableDictionary *close = self.dockCommand.mutableCopy;
    close[@"open"] = @NO;
    close[@"demo"] = @"live";
    [self applyDock:close screen:NSScreen.mainScreen seconds:0];
}

// The panel stays click-through except over the boxes the page reports: the swarm while there is an answer, the
// captions while they open it, and the open answer panel. A press that started on the page keeps the pointer.
- (void)updateMouseHitTest {
    if (!self.panel) return;
    BOOL take = NO;
    if (self.smokeSeconds == nil) {
        NSRect pf = self.panel.frame;
        NSPoint at = NSEvent.mouseLocation;
        NSPoint page = NSMakePoint(at.x - NSMinX(pf), NSMaxY(pf) - at.y);  // The page measures down from its top.
        for (NSValue *rect in self.hitRects) {
            if (NSPointInRect(page, rect.rectValue)) take = YES;
        }
        if (!take && !self.panel.ignoresMouseEvents && NSEvent.pressedMouseButtons != 0) take = YES;
    }
    BOOL wasInteractive = !self.panel.ignoresMouseEvents;
    if (wasInteractive && !take) {
        // Once ignoresMouseEvents is YES, AppKit stops delivering mouse events so WKWebView never fires pointerleave.
        // Move the pointer out of bounds for CSS :hover and clear JS hover state directly.
        NSEvent *leave = [NSEvent mouseEventWithType:NSEventTypeMouseMoved
                                            location:NSMakePoint(-1, -1)
                                       modifierFlags:0
                                           timestamp:NSProcessInfo.processInfo.systemUptime
                                        windowNumber:self.panel.windowNumber
                                             context:nil
                                         eventNumber:0
                                          clickCount:0
                                            pressure:0];
        if (leave) [self.webView mouseMoved:leave];
    }
    if (self.panel.ignoresMouseEvents == take) self.panel.ignoresMouseEvents = !take;
    if (wasInteractive && !take) {
        [self.webView evaluateJavaScript:@"window.rookPresenceHost?.clearHover()" completionHandler:nil];
    }
}

- (void)userContentController:(WKUserContentController *)controller didReceiveScriptMessage:(WKScriptMessage *)message {
    (void)controller;
    if (!message.frameInfo.isMainFrame || ![message.name isEqualToString:@"rookPanel"]
        || ![message.body isKindOfClass:[NSDictionary class]]) return;
    NSDictionary *body = (NSDictionary *)message.body;
    NSString *action = [body[@"action"] isKindOfClass:[NSString class]] ? body[@"action"] : @"";
    if ([action isEqualToString:@"panel_state"]) {
        BOOL nextOpen = [body[@"open"] respondsToSelector:@selector(boolValue)] && [body[@"open"] boolValue];
        NSMutableArray<NSValue *> *rects = [NSMutableArray array];
        for (id hit in [body[@"hits"] isKindOfClass:[NSArray class]] ? body[@"hits"] : @[]) {
            if (![hit isKindOfClass:[NSArray class]] || [hit count] != 4) continue;
            CGFloat v[4];
            BOOL ok = YES;
            for (NSUInteger k = 0; k < 4; k++) {
                id n = hit[k];
                ok = ok && [n isKindOfClass:[NSNumber class]];
                v[k] = ok ? [n doubleValue] : 0;
            }
            if (ok) [rects addObject:[NSValue valueWithRect:NSMakeRect(v[0], v[1], v[2], v[3])]];
        }
        self.hitRects = rects;
        CGFloat (^size)(id) = ^CGFloat(id v) {
            double d = [v isKindOfClass:[NSNumber class]] ? [v doubleValue] : 0;
            return isfinite(d) && d > 0 ? (CGFloat)round(MIN(d, 10000.0)) : 0;
        };
        CGFloat nextWidth = size(body[@"minWidth"]), nextHeight = size(body[@"minHeight"]);
        BOOL resize = nextWidth != self.minWidth || nextHeight != self.minHeight;
        self.minWidth = nextWidth;
        self.minHeight = nextHeight;
        // keys turns off at once when the answer panel closes; open stays on while it fades out.
        BOOL nextKeys = [body[@"keys"] respondsToSelector:@selector(boolValue)] ? [body[@"keys"] boolValue] : nextOpen;
        BOOL becomeKey = NO;
        if (nextKeys != self.panel.takesKeys && self.panel) {
            self.panel.takesKeys = nextKeys;
            if (nextKeys && self.smokeSeconds == nil) {
                becomeKey = YES;
            } else if (!nextKeys && self.panel.isKeyWindow) {
                // Hand the keyboard back to the app the owner was in: a panel ordered out gives up key.
                [self.panel orderOut:nil];
                [self.panel orderFrontRegardless];
            }
        }
        if (nextOpen != self.panelOpen && self.panel) {
            self.panelOpen = nextOpen;
            resize = YES;
        }
        [self watchOutsideClicks:self.panelOpen && !self.dockOpen && ![body[@"docked"] isEqual:@YES]];
        if (resize && self.panel && !self.dockOpen && !self.motionTimer) {
            NSScreen *scr = self.panel.screen ?: NSScreen.mainScreen;
            NSRect next = [self panelFrameOn:scr];
            if (!NSEqualRects(next, self.panel.frame)) [self.panel setFrame:next display:YES];
        }
        if (becomeKey && self.panel && self.panel.takesKeys) {
            // Non-activating panel: becoming key routes keyboard input and first-click controls immediately without
            // activating RookHelper or stealing menu-bar focus from the front app.
            [self.panel makeKeyAndOrderFront:nil];
            if (self.webView && self.panel.firstResponder != self.webView) {
                [self.panel makeFirstResponder:self.webView];
            }
        }
#ifdef ROOK_METAL
        NSArray *stage = body[@"stage"];
        if (self.dust && [stage isKindOfClass:NSArray.class] && stage.count == 3) {
            for (id n in stage) if (![n isKindOfClass:NSNumber.class] || !isfinite([n doubleValue])) return;
            CGFloat zoom = MIN(4, MAX(0.1, [stage[2] doubleValue]));
            CGFloat anchor = NSHeight(self.dust.superview.bounds) - 110 - NSMidY(self.dust.frame);
            [self.dust.layer setAffineTransform:CGAffineTransformMake(zoom, 0, 0, zoom, [stage[0] doubleValue],
                                                                    -[stage[1] doubleValue] + anchor * (1 - zoom))];
        } else if (self.dust) {
            [self.dust.layer setAffineTransform:CGAffineTransformIdentity];
        }
#endif
        [self updateMouseHitTest];
    } else if ([action isEqualToString:@"drag"] && !self.dockOpen) {
        if (![body[@"dx"] isKindOfClass:NSNumber.class] || ![body[@"dy"] isKindOfClass:NSNumber.class]) return;
        double dx = [body[@"dx"] doubleValue], dy = [body[@"dy"] doubleValue];
        if (!isfinite(dx) || !isfinite(dy)) return;
        NSScreen *screen = self.panel.screen ?: NSScreen.mainScreen;
        if (!self.dragging) {
            [self cancelMotion];
            NSRect current = self.panel.frame, home = [self panelFrameOn:screen];
            self.dragOffset = NSMakePoint(NSMinX(current) - NSMinX(home), NSMinY(current) - NSMinY(home));
            self.dragging = YES;
        }
        self.dragOffset = NSMakePoint(self.dragOffset.x + dx, self.dragOffset.y - dy);
        [self.panel setFrame:[self panelFrameOn:screen] display:YES];
    } else if ([action isEqualToString:@"drag_end"] && self.dragging) {
        self.dragging = NO;
        __weak typeof(self) weakSelf = self;
        self.returnTimer = [NSTimer scheduledTimerWithTimeInterval:kReturnSeconds repeats:NO block:^(NSTimer *timer) {
            (void)timer;
            AppDelegate *app = weakSelf;
            app.returnTimer = nil;
            app.dragOffset = NSZeroPoint;
            NSScreen *screen = app.panel.screen ?: NSScreen.mainScreen;
            [app moveOn:screen to:[app panelFrameOn:screen] seconds:0.7];
        }];
    } else if ([action isEqualToString:@"open_url"]) {
        NSString *raw = [body[@"url"] isKindOfClass:[NSString class]] ? body[@"url"] : nil;
        NSURL *url = raw ? [NSURL URLWithString:raw] : nil;
        NSString *scheme = url.scheme.lowercaseString;
        if (url && ([scheme isEqualToString:@"http"] || [scheme isEqualToString:@"https"])) {
            [[NSWorkspace sharedWorkspace] openURL:url];
        }
    } else if ([action isEqualToString:@"typed"]) {  // The owner typed in the panel's box: Rook takes it as typed.
        NSString *text = [body[@"text"] isKindOfClass:[NSString class]] ? body[@"text"] : @"";
        NSArray *images = [body[@"images"] isKindOfClass:[NSArray class]] ? body[@"images"] : @[];  // base64, in order.
        if (text.length > 0 || images.count > 0) emitJSON(@{@"type": @"typed", @"text": text, @"images": images});
    } else if ([action isEqualToString:@"permission"]) {
        NSString *card = body[@"card"];
        NSDictionary *answers = body[@"answers"];
        if (![card isKindOfClass:[NSString class]] || !card.length || !isJSONBool(body[@"allow"])
            || ![answers isKindOfClass:[NSDictionary class]]) return;
        for (id key in answers) {
            if (![key isKindOfClass:[NSString class]] || ![answers[key] isKindOfClass:[NSString class]]) return;
        }
        emitJSON(@{@"event": action, @"allow": body[@"allow"], @"card": card, @"answers": answers});
    } else if ([action isEqualToString:@"interrupt"] || [action isEqualToString:@"panel_close"]) {
        emitJSON(@{@"event": action});
    } else if ([action isEqualToString:@"debug_replay"]) {
        if (body[@"shift"] && (!isJSONBool(body[@"shift"]) || ![body[@"shift"] boolValue])) return;
        emitJSON(@{@"event": action, @"shift": @YES});
    } else if ([@[@"shown", @"closed", @"show_error", @"rendered", @"open_media"] containsObject:action]) {
        emitViewerEvent(action, body);
    } else if ([action isEqualToString:@"loop_click"] && isJSONBool(body[@"shift"])) {
        emitJSON(@{@"event": action, @"shift": body[@"shift"]});
    } else if ([action isEqualToString:@"answer_closed"] && [body[@"answer"] isKindOfClass:[NSString class]]
               && isJSONBool(body[@"newest"])) {
        emitJSON(@{@"event": action, @"answer": body[@"answer"], @"newest": body[@"newest"]});
    } else if ([action isEqualToString:@"copy_text"]) {
        NSString *text = [body[@"text"] isKindOfClass:[NSString class]] ? body[@"text"] : nil;
        if (text.length > 0) {
            NSPasteboard *pb = [NSPasteboard generalPasteboard];
            [pb clearContents];
            [pb setString:text forType:NSPasteboardTypeString];
        }
    }
}

// The screen that holds most of the front app's front window, or nil when no other app has a window on screen.
// Window bounds need no permission.
- (NSScreen *)activeScreen {
    NSRunningApplication *front = NSWorkspace.sharedWorkspace.frontmostApplication;
    if (!front || front.processIdentifier == getpid()) return nil;
    NSDictionary *info = appWindows(front.processIdentifier).firstObject;
    CGRect bounds = CGRectZero;
    if (!info || !CGRectMakeWithDictionaryRepresentation(
            (__bridge CFDictionaryRef)info[(__bridge NSString *)kCGWindowBounds], &bounds)) return nil;
    // CoreGraphics measures down from the top of the menu bar's screen, AppKit up from its bottom.
    CGFloat top = NSMaxY(NSScreen.screens.firstObject.frame);
    NSRect window = NSMakeRect(bounds.origin.x, top - CGRectGetMaxY(bounds), bounds.size.width, bounds.size.height);
    NSScreen *best = nil;
    CGFloat most = 0;
    for (NSScreen *screen in NSScreen.screens) {
        NSRect overlap = NSIntersectionRect(window, screen.frame);
        if (overlap.size.width * overlap.size.height > most) {
            most = overlap.size.width * overlap.size.height;
            best = screen;
        }
    }
    return best;
}

// Focus is on the active screen. If that is another screen, the panel moves there once focus has stayed there
// kFollowSettle in a turn or kFollowRest at rest, so a quick pass never moves it. With one screen nothing happens.
- (void)followActiveScreen {
    if (self.dockOpen || self.dragging || self.returnTimer || self.motionTimer) return;
    NSScreen *target = NSScreen.screens.count > 1 ? [self activeScreen] : nil;
    if (!target) return;
    if (NSEqualRects(target.frame, self.panel.screen.frame)) {  // Back on the panel's screen: a pending move ends.
        [self.followTimer invalidate];
        self.followTimer = nil;
        return;
    }
    if (self.followTimer && NSEqualRects(target.frame, self.followTarget.frame)) return;  // Already waiting for it.
    [self.followTimer invalidate];
    self.followTarget = target;
    __weak typeof(self) weakSelf = self;
    self.followTimer = [NSTimer scheduledTimerWithTimeInterval:(self.atRest ? kFollowRest : kFollowSettle)
                                                       repeats:NO
                                                         block:^(NSTimer *timer) {
        (void)timer;
        AppDelegate *strongSelf = weakSelf;
        if (!strongSelf) return;
        strongSelf.followTimer = nil;
        NSScreen *now = [strongSelf activeScreen];  // Focus must still be there when the wait ends.
        if (now && NSEqualRects(now.frame, strongSelf.followTarget.frame)) {
            [strongSelf.panel setFrame:[strongSelf panelFrameOn:now] display:YES];
        }
    }];
}

- (void)loadPresenceInto:(WKWebView *)webView {
    NSURL *url = [NSURL URLWithString:self.urlString];
    if (!isLoopbackURL(url)) {
        emitJSON(@{@"type": @"error", @"error": [NSString stringWithFormat:@"Refusing non-loopback URL: %@", self.urlString]});
        dispatch_async(dispatch_get_main_queue(), ^{ [NSApp terminate:nil]; });
        return;
    }
    self.allowedScheme = url.scheme.lowercaseString;
    self.allowedHost = url.host.lowercaseString;
    self.allowedPort = url.port;
    NSMutableURLRequest *req = [NSMutableURLRequest requestWithURL:url];
    if (self.token.length > 0) {
        [req setValue:self.token forHTTPHeaderField:@"X-Rook-Presence-Token"];
    }
    [webView loadRequest:req];
}

- (void)webView:(WKWebView *)webView
decidePolicyForNavigationAction:(WKNavigationAction *)navigationAction
decisionHandler:(void (^)(WKNavigationActionPolicy))decisionHandler {
    (void)webView;
    NSURL *target = navigationAction.request.URL;
    BOOL samePort = ((self.allowedPort == nil && target.port == nil)
                     || (self.allowedPort != nil && [self.allowedPort isEqualToNumber:target.port]));
    BOOL sameOrigin = (target != nil
                       && self.allowedScheme != nil
                       && self.allowedHost != nil
                       && [target.scheme.lowercaseString isEqualToString:self.allowedScheme]
                       && [target.host.lowercaseString isEqualToString:self.allowedHost]
                       && samePort);
    if (!sameOrigin) {
        emitJSON(@{@"type": @"blocked_navigation", @"url": target.absoluteString ?: @""});
        decisionHandler(WKNavigationActionPolicyCancel);
        return;
    }
    decisionHandler(WKNavigationActionPolicyAllow);
}

#ifdef ROOK_METAL
- (void)webView:(WKWebView *)webView didCommitNavigation:(WKNavigation *)navigation {
    (void)webView; (void)navigation;
    [self.dust stop];
}
#endif

- (void)webView:(WKWebView *)webView didFinishNavigation:(WKNavigation *)navigation {
    (void)navigation;
    self.finishedLoad = YES;
    emitJSON(@{
        @"type": @"ready",
        @"url": webView.URL.absoluteString ?: self.urlString,
        @"active": @(NSApp.isActive),
        @"ignoresMouseEvents": @(self.panel.ignoresMouseEvents),
        @"isOpaque": @(self.panel.isOpaque),
    });
}

- (void)webView:(WKWebView *)webView didFailNavigation:(WKNavigation *)navigation withError:(NSError *)error {
    (void)webView; (void)navigation;
    emitJSON(@{@"type": @"error", @"error": error.localizedDescription ?: @"Navigation failed"});
}

- (void)webView:(WKWebView *)webView didFailProvisionalNavigation:(WKNavigation *)navigation withError:(NSError *)error {
    (void)webView; (void)navigation;
    emitJSON(@{@"type": @"error", @"error": error.localizedDescription ?: @"Provisional navigation failed"});
}

- (void)emitSmokeAndExit {
    BOOL active = NSApp.isActive;
    BOOL ignores = self.panel.ignoresMouseEvents;
    BOOL opaque = self.panel.isOpaque;
    void (^finish)(NSDictionary *) = ^(NSDictionary *hostInfo) {
#ifdef ROOK_METAL
        DustLayer *layer = (DustLayer *)self.dust.layer;
        if ([hostInfo[@"metal"] boolValue]) {
            NSMutableDictionary *info = hostInfo.mutableCopy;
            info[@"frames"] = @(self.dust.frames);
            hostInfo = info;
        }
        @synchronized(layer.samples) {
            if (layer.callbacks.count) emitJSON(@{@"type": @"metal_callbacks", @"seconds": layer.callbacks.copy});
            if (layer.samples.count) emitJSON(@{@"type": @"metal_presented", @"seconds": layer.samples.copy});
        }
#endif
        emitJSON(@{
            @"type": @"smoke",
            @"loaded": @(self.finishedLoad),
            @"active": @(active),
            @"ignoresMouseEvents": @(ignores),
            @"isOpaque": @(opaque),
            @"host": hostInfo ?: @{},
        });
        [NSApp terminate:nil];
    };
    if (!self.webView) {
        finish(@{});
        return;
    }
    [self.webView evaluateJavaScript:@"window.rookPresenceHost ? window.rookPresenceHost.info() : {}"
                   completionHandler:^(id result, NSError *error) {
        (void)error;
        finish([result isKindOfClass:[NSDictionary class]] ? (NSDictionary *)result : @{});
    }];
}

// Kinds the helper handles itself, on the main queue. Return NO to send the line to the page.
- (BOOL)handleNativeKind:(NSString *)kind message:(NSDictionary *)message {
    if ([kind isEqualToString:@"panel"]) {
        NSNumber *revision = message[@"revision"];
        if (![revision isKindOfClass:NSNumber.class] || isJSONBool(revision) || revision.doubleValue < 0
            || revision.doubleValue != floor(revision.doubleValue) || !isJSONBool(message[@"open"])
            || ![message[@"demo"] isKindOfClass:NSString.class]) return YES;
        NSScreen *screen = self.panel.screen ?: NSScreen.mainScreen;
        BOOL open = [message[@"open"] boolValue];
        [self applyDock:message screen:screen seconds:open ? 0.8 : (self.dockOpen ? 0.7 : 0)];
        return YES;
    }
    if ([kind isEqualToString:@"talk_keys"]) {
        [self.eventTap armKeys:message[@"keys"] ts:[[NSProcessInfo processInfo] systemUptime] isDown:nil];
        return YES;
    }
    if ([kind isEqualToString:@"overlay"]) {  // Rook's state tells a turn from rest. The page reads the line too.
        NSDictionary *overlay = [message[@"overlay"] isKindOfClass:[NSDictionary class]] ? message[@"overlay"] : nil;
        NSString *state = [overlay[@"state"] isKindOfClass:[NSString class]] ? overlay[@"state"] : nil;
        if (state) {  // At rest as Linux's is_home: no turn shows, or a quiet one that stays at rest.
            self.atRest = [@[@"ready", @"hidden", @"result", @"error"] containsObject:state]
                || ([state isEqualToString:@"thinking"] && [overlay[@"quiet"] isEqual:@YES]);
        }
    }
    return NO;
}

- (void)startStdinReader {
    __weak typeof(self) weakSelf = self;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
        char *buf = NULL;  // getline grows it, so a line of any length arrives whole.
        size_t cap = 0;
        ssize_t got;
        BOOL quit = NO;
        while ((got = getline(&buf, &cap, stdin)) > 0) {
            @autoreleasepool {  // This loop lives as long as Rook, so free each line's objects as it goes.
                NSData *data = [NSData dataWithBytes:buf length:(NSUInteger)got];
                id obj = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
                if (![obj isKindOfClass:[NSDictionary class]]) continue;
                NSDictionary *dict = (NSDictionary *)obj;
                if ([dict[@"quit"] respondsToSelector:@selector(boolValue)] && [dict[@"quit"] boolValue]) {
                    dispatch_async(dispatch_get_main_queue(), ^{ [NSApp terminate:nil]; });
                    quit = YES;
                    break;
                }
                NSString *kind = [dict[@"event"] isKindOfClass:[NSString class]] ? dict[@"event"] : @"state";
                dispatch_async(dispatch_get_main_queue(), ^{
                    AppDelegate *strongSelf = weakSelf;
                    if (!strongSelf || [strongSelf handleNativeKind:kind message:dict]) return;
                    NSData *kindData = [NSJSONSerialization dataWithJSONObject:@[kind] options:0 error:nil];
                    NSData *jsonData = [NSJSONSerialization dataWithJSONObject:dict options:0 error:nil];
                    if (!kindData || !jsonData) return;
                    NSString *kindArr = [[NSString alloc] initWithData:kindData encoding:NSUTF8StringEncoding];
                    NSString *jsonStr = [[NSString alloc] initWithData:jsonData encoding:NSUTF8StringEncoding];
                    NSString *js = [NSString stringWithFormat:
                        @"window.rookPresenceHost && window.rookPresenceHost.apply((%@)[0], %@);", kindArr, jsonStr];
                    [strongSelf.webView evaluateJavaScript:js completionHandler:nil];
                });
            }
        }
        free(buf);
        if (!quit && weakSelf.smokeSeconds == nil) {
            dispatch_async(dispatch_get_main_queue(), ^{ [NSApp terminate:nil]; });
        }
    });
}

@end

// Launcher mode: launchd runs Rook.app, and Rook.app runs Rook's Python as its child. macOS charges each
// permission to the responsible process, so every grant belongs to this signed bundle, not to Python.
static volatile pid_t gChild = 0;

static void forwardSignal(int sig) {
    pid_t child = gChild;
    if (child > 0) kill(child, sig);
}

static int runLauncher(int argc, const char *argv[], int first) {
    if (first >= argc) {
        fprintf(stderr, "Usage: RookHelper --launch PROGRAM [ARGS...]\n");
        return 2;
    }
    NSString *me = NSBundle.mainBundle.executablePath;
    if (me) setenv("ROOK_MAC_HELPER", me.fileSystemRepresentation, 1);
    struct sigaction sa = {0};
    sa.sa_handler = forwardSignal;
    sigemptyset(&sa.sa_mask);
    sigaction(SIGTERM, &sa, NULL);
    sigaction(SIGINT, &sa, NULL);
    sigaction(SIGHUP, &sa, NULL);
    pid_t pid = 0;
    int err = posix_spawn(&pid, argv[first], NULL, NULL, (char *const *)&argv[first], environ);
    if (err) {
        fprintf(stderr, "Rook.app could not start %s: %s\n", argv[first], strerror(err));
        return 127;
    }
    gChild = pid;
    int status = 0;
    while (waitpid(pid, &status, 0) < 0) {
        if (errno != EINTR) return 1;
    }
    if (WIFEXITED(status)) return WEXITSTATUS(status);  // A clean stop exits 0, so launchd leaves Rook down.
    return WIFSIGNALED(status) ? 128 + WTERMSIG(status) : 1;
}

static int runLaunchctl(const char *args[]) {
    pid_t pid = 0;
    if (posix_spawn(&pid, args[0], NULL, NULL, (char *const *)args, environ) != 0) return 1;
    int status = 0;
    pid_t waited;
    do { waited = waitpid(pid, &status, 0); } while (waited < 0 && errno == EINTR);
    return waited == pid && WIFEXITED(status) ? WEXITSTATUS(status) : 1;
}

// Finder and System Settings' "Quit & Reopen" use launchd for both first start and restart.
static int kickLaunchd(void) {
    NSString *label = NSProcessInfo.processInfo.environment[@"ROOK_LAUNCHD_LABEL"] ?: @"com.rook.companion";
    if (label.length == 0 || [label containsString:@"/"]) return 1;
    NSString *domain = [NSString stringWithFormat:@"gui/%u", getuid()];
    NSString *target = [domain stringByAppendingPathComponent:label];
    const char *kick[] = {"/bin/launchctl", "kickstart", "-k", target.UTF8String, NULL};
    int status = runLaunchctl(kick);
    if (status == 0) return 0;

    NSString *agents = [NSHomeDirectory() stringByAppendingPathComponent:@"Library/LaunchAgents"];
    NSString *plist = [agents stringByAppendingPathComponent:[label stringByAppendingPathExtension:@"plist"]];
    if (![NSFileManager.defaultManager isReadableFileAtPath:plist]) return status;
    const char *bootstrap[] = {"/bin/launchctl", "bootstrap", domain.UTF8String, plist.fileSystemRepresentation, NULL};
    return runLaunchctl(bootstrap);
}

// Read each permission without a prompt. Run from Rook (or under the launcher), the answer is Rook.app's.
static int runCheckAccess(void) {
    NSString *mic = @"not asked";
    switch ([AVCaptureDevice authorizationStatusForMediaType:AVMediaTypeAudio]) {
        case AVAuthorizationStatusAuthorized: mic = @"allowed"; break;
        case AVAuthorizationStatusDenied: mic = @"denied"; break;
        case AVAuthorizationStatusRestricted: mic = @"restricted"; break;
        default: break;
    }
    emitJSON(@{@"type": @"access", @"microphone": mic, @"input": @(CGPreflightListenEventAccess()),
               @"screen": @(CGPreflightScreenCaptureAccess()), @"accessibility": AXIsProcessTrusted() ? @YES : @NO});
    return 0;
}

// Show Apple's own prompt for one permission, which also adds Rook to its list in System Settings.
static int runRequestAccess(NSString *grant) {
    if ([grant isEqualToString:@"microphone"]) {
        dispatch_semaphore_t answered = dispatch_semaphore_create(0);
        [AVCaptureDevice requestAccessForMediaType:AVMediaTypeAudio completionHandler:^(BOOL granted) {
            (void)granted;
            dispatch_semaphore_signal(answered);
        }];
        dispatch_semaphore_wait(answered, dispatch_time(DISPATCH_TIME_NOW, (int64_t)(120 * NSEC_PER_SEC)));
        return runCheckAccess();
    }
    NSApplication *app = NSApplication.sharedApplication;
    [app setActivationPolicy:NSApplicationActivationPolicyAccessory];
    [app finishLaunching];
    if ([grant isEqualToString:@"input"]) {
        CGRequestListenEventAccess();
    } else if ([grant isEqualToString:@"screen"]) {
        CGRequestScreenCaptureAccess();
    } else if ([grant isEqualToString:@"accessibility"]) {
        AXIsProcessTrustedWithOptions((__bridge CFDictionaryRef)@{(__bridge NSString *)kAXTrustedCheckOptionPrompt: @YES});
    } else {
        fprintf(stderr, "Usage: RookHelper --request-access microphone|input|screen|accessibility\n");
        return 2;
    }
    // Let LaunchServices register the accessory while macOS presents its asynchronous prompt.
    [NSRunLoop.mainRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.5]];
    return runCheckAccess();
}

// Screenshot mode: the front app's front window only, never a screen region, another window or Rook's own panel.
// It prints one JSON line (app, title, width, height, jpeg as base64, or error) and exits. ScreenCaptureKit answers
// on a queue of its own, so each answer hops to the main queue, which the main run loop serves until it exits.
static void finishCapture(NSDictionary *payload) {
    dispatch_async(dispatch_get_main_queue(), ^{
        emitJSON(payload);
        exit(payload[@"error"] ? 1 : 0);
    });
}

static int runCaptureFocused(double maxWidth) {
    if (!isfinite(maxWidth) || maxWidth <= 0) {
        emitJSON(@{@"error": @"Usage: RookHelper --capture-focused --max-width PIXELS"});
        return 2;
    }
    [NSApplication sharedApplication];  // Connects to the window server before any window call.
    if (!CGPreflightScreenCaptureAccess()) {  // Read only: a screenshot never opens macOS's prompt.
        emitJSON(@{@"error": @"Screen Recording is not allowed for Rook.app."});
        return 1;
    }
    NSRunningApplication *front = NSWorkspace.sharedWorkspace.frontmostApplication;
    if (!front || [front.bundleIdentifier isEqualToString:NSBundle.mainBundle.bundleIdentifier]) {
        emitJSON(@{@"error": @"No other app is in front."});
        return 1;
    }
    pid_t pid = front.processIdentifier;
    NSString *app = front.localizedName ?: @"";
    NSMutableArray<NSNumber *> *windowIDs = [NSMutableArray array];
    for (NSDictionary *info in appWindows(pid)) {
        id number = info[(__bridge NSString *)kCGWindowNumber];
        if ([number isKindOfClass:[NSNumber class]]) [windowIDs addObject:number];
    }
    if (windowIDs.count == 0) {
        emitJSON(@{@"error": @"The front app has no window on screen."});
        return 1;
    }
    [SCShareableContent getShareableContentExcludingDesktopWindows:YES onScreenWindowsOnly:YES
                                                 completionHandler:^(SCShareableContent *content, NSError *error) {
        SCWindow *window = nil;
        for (NSNumber *wanted in windowIDs) {  // The frontmost one that ScreenCaptureKit lists.
            for (SCWindow *candidate in content.windows) {
                if (candidate.windowID == wanted.unsignedIntValue) {
                    window = candidate;
                    break;
                }
            }
            if (window) break;
        }
        if (!window) {
            finishCapture(@{@"error": error.localizedDescription ?: @"ScreenCaptureKit does not list the front window."});
            return;
        }
        SCContentFilter *filter = [[SCContentFilter alloc] initWithDesktopIndependentWindow:window];
        double scale = filter.pointPixelScale > 0 ? filter.pointPixelScale : 1.0;
        double width = filter.contentRect.size.width * scale, height = filter.contentRect.size.height * scale;
        if (!(width >= 1 && height >= 1)) {  // Also refuses a size that is not a number.
            finishCapture(@{@"error": @"The front window has no size."});
            return;
        }
        double shrink = MIN(1.0, maxWidth / width);  // The window's own pixels, at most maxWidth wide.
        SCStreamConfiguration *config = [[SCStreamConfiguration alloc] init];
        config.width = (size_t)MAX(1.0, round(width * shrink));
        config.height = (size_t)MAX(1.0, round(height * shrink));
        config.scalesToFit = YES;
        config.showsCursor = NO;
        config.ignoreShadowsSingleWindow = YES;  // The shadow never shrinks or clips the window in the image.
        NSString *title = window.title ?: @"";
        [SCScreenshotManager captureImageWithFilter:filter configuration:config
                                  completionHandler:^(CGImageRef image, NSError *captureError) {
            if (!image) {
                finishCapture(@{@"error": captureError.localizedDescription ?: @"The capture returned no image."});
                return;
            }
            // The image lives only for this handler, so it is encoded here. Quality 0.8 matches grim's default.
            NSBitmapImageRep *rep = [[NSBitmapImageRep alloc] initWithCGImage:image];
            NSData *jpeg = [rep representationUsingType:NSBitmapImageFileTypeJPEG
                                             properties:@{NSImageCompressionFactor: @0.8}];
            if (jpeg.length == 0) {
                finishCapture(@{@"error": @"The window could not be encoded as JPEG."});
                return;
            }
            finishCapture(@{@"app": app, @"title": title, @"width": @(CGImageGetWidth(image)),
                            @"height": @(CGImageGetHeight(image)), @"jpeg": [jpeg base64EncodedStringWithOptions:0]});
        }];
    }];
    CFRunLoopRun();  // On the main thread it waits on the main queue, so it returns only if stopped.
    emitJSON(@{@"error": @"The capture ended with no answer."});
    return 1;
}

// Media key mode: one press of the system play/pause key, which macOS sends to its own Now Playing app. Posting a key
// needs Accessibility, which is read first, so a helper without it posts nothing and never opens macOS's prompt. It
// prints one JSON line (ok, or error) and exits.
static NSEvent *playKeyEvent(int state) {
    return [NSEvent otherEventWithType:NSEventTypeSystemDefined location:NSZeroPoint
                         modifierFlags:(NSEventModifierFlags)(state << 8) timestamp:0 windowNumber:0 context:nil
                               subtype:NX_SUBTYPE_AUX_CONTROL_BUTTONS data1:(NX_KEYTYPE_PLAY << 16) | (state << 8)
                                 data2:-1];
}

static int runMediaKey(const char *key) {
    if (!key || strcmp(key, "play") != 0) {
        emitJSON(@{@"error": @"Usage: RookHelper --media-key play"});
        return 2;
    }
    if (!AXIsProcessTrusted()) {
        emitJSON(@{@"error": @"Accessibility is not allowed for Rook.app."});
        return 1;
    }
    // Each NSEvent owns its CGEvent, so both live until the end of this function.
    NS_VALID_UNTIL_END_OF_SCOPE NSEvent *down = playKeyEvent(NX_KEYDOWN);
    NS_VALID_UNTIL_END_OF_SCOPE NSEvent *up = playKeyEvent(NX_KEYUP);
    CGEventRef downEvent = down.CGEvent, upEvent = up.CGEvent;
    if (!downEvent || !upEvent) {  // Both exist before either is posted, so a key never stays down.
        emitJSON(@{@"error": @"The play/pause key event could not be made."});
        return 1;
    }
    CGEventPost(kCGHIDEventTap, downEvent);
    CGEventPost(kCGHIDEventTap, upEvent);
    emitJSON(@{@"ok": @YES});
    return 0;
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        if (argc == 1 || (argc == 2 && strncmp(argv[1], "-psn_", 5) == 0)) {
            return kickLaunchd();
        }
        if (strcmp(argv[1], "--launch") == 0) {
            return runLauncher(argc, argv, 2);
        }
        if (strcmp(argv[1], "--check-access") == 0) {
            return runCheckAccess();
        }
        if (strcmp(argv[1], "--request-access") == 0) {
            return runRequestAccess(argc > 2 ? [NSString stringWithUTF8String:argv[2]] : @"");
        }
        if (strcmp(argv[1], "--capture-focused") == 0) {
            return runCaptureFocused(argc > 3 && strcmp(argv[2], "--max-width") == 0 ? atof(argv[3]) : 0.0);
        }
        if (strcmp(argv[1], "--media-key") == 0) {
            return runMediaKey(argc > 2 ? argv[2] : NULL);
        }
        NSString *url = @"http://127.0.0.1:47326/presence";
        CGFloat width = 220.0;
        CGFloat height = 220.0;
        BOOL enableKeys = NO;
        BOOL testKeys = NO;
        NSString *talkKeys = nil;
        NSNumber *smokeSeconds = nil;

        for (int i = 1; i < argc; i++) {
            NSString *arg = [NSString stringWithUTF8String:argv[i]];
            if ([arg isEqualToString:@"--url"] && i + 1 < argc) {
                url = [NSString stringWithUTF8String:argv[++i]];
            } else if ([arg isEqualToString:@"--width"] && i + 1 < argc) {
                width = atof(argv[++i]);
            } else if ([arg isEqualToString:@"--height"] && i + 1 < argc) {
                height = atof(argv[++i]);
            } else if ([arg isEqualToString:@"--enable-keys"]) {
                enableKeys = YES;
            } else if ([arg isEqualToString:@"--test-keys"]) {
                testKeys = YES;
            } else if ([arg isEqualToString:@"--talk-keys"] && i + 1 < argc) {
                talkKeys = [NSString stringWithUTF8String:argv[++i]];
            } else if ([arg isEqualToString:@"--smoke-seconds"] && i + 1 < argc) {
                smokeSeconds = @(atof(argv[++i]));
            }
        }

        if (testKeys) {
            return runKeyTestMode(talkKeys);
        }

        [NSApplication sharedApplication];
        AppDelegate *delegate = [[AppDelegate alloc] init];
        delegate.urlString = url;
        delegate.width = width;
        delegate.height = height;
        delegate.enableKeys = enableKeys;
        delegate.talkKeys = talkKeys;
        delegate.smokeSeconds = smokeSeconds;
        delegate.token = NSProcessInfo.processInfo.environment[@"ROOK_PRESENCE_TOKEN"];
        NSApp.delegate = delegate;
        [NSApp run];
    }
    return 0;
}
