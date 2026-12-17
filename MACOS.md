# macOS feasibility and validation

Source: `origin/add-mtouch2-driver` at `b161d5e`. Working branch:
`codex/macos-calibration`. `origin/main` contains only `.gitignore`.

## What is feasible

| Goal | Assessment |
|---|---|
| Read the MTouch2 USB sensor on Mac | Confirmed with PyUSB + libusb on this Mac |
| Browser demo, sensor tuning and calibration | Portable NumPy/stdlib processing; simulation tested on Mac |
| Position correction | Nine-point perspective fit, agreeing taps, raw tracking without smoothing, rejection of degenerate/high-error fits |
| Desktop taps and drags | Working in the user's physical test, with remaining noise, lag and position complaints |
| Trackpad and scrolling | Relative motion, tap-to-click, tap-and-hold drag, two-finger pixel scrolling and a one-finger scroll mode are implemented; physical acceptance of these new modes is pending |
| Popup keyboard | Native floating keyboard shows/hides for recognised text fields, with Always visible/Off alternatives; tested with a controlled editor |
| Multiple touches visualised inside the demo | Existing detector/tracker supports multiple fingers; limited by sensor signal quality |
| Native touch events/gestures in arbitrary Mac apps | Not supplied by this port; mouse injection represents one pointer. Requires separate research and app/OS integration |
| Reliable resting fingers or slow drags | Unresolved sensor/protocol problem inherited from Linux; geometric calibration cannot restore an absent signal |

The macOS backend uses `ctypes` with public CoreGraphics/CoreFoundation APIs,
without adding Python dependencies. It uses global display bounds rather than
framebuffer pixel dimensions, handles displays at negative origins, and refuses
ambiguous display selection. Two fingers release a held button and switch to
scrolling; lifting one cannot turn the gesture into a click. Normal exit, Ctrl+C,
SIGTERM, USB errors, read timeouts and display removal all reach mouse-button cleanup. Abrupt
process termination such as SIGKILL cannot execute cleanup.

USB behaviour remains bulk IN on `0x88` only, plus standard configuration and
interface management. No vendor commands, bulk OUT, firmware modification or
automatic reconnect was added. Already configured devices avoid a redundant
configuration reset. Disconnects require restarting the program.

## Mac input controls

`tools/macos_control.py` serves loopback port 8793 and owns at most one driver
child. Start/Stop, input mode, cursor gain, scroll gain, direction and the
responsive profile are available in `macos-control.html`. It starts stopped;
Start launches the chosen mode, and Stop or controller exit sends SIGTERM so
the driver releases its button. Local preferences use ignored
`settings.macos.json`. Calibration remains in the main `settings.json`.
Touchscreen is the startup default; selecting another mode is temporary for
that controller session. Speeds and keyboard preference are retained.

Trackpad mode re-anchors a new contact at the existing cursor instead of jumping
to an absolute sensor position. One finger moves without holding a button. A
short stationary tap clicks; another nearby tap within 350 ms starts a drag
with double-click state. Two fingers scroll. Single-finger Scroll mode is a
fallback for unreliable finger separation. These are mouse/scroll events rather
than native pinch, rotate or desktop-swipe gestures.

## Touch keyboard

The optional `macos/TouchKeyboard.swift` helper uses AppKit/SwiftUI and public
Accessibility/CoreGraphics APIs. Build with `bash tools/build-keyboard.sh` using
the existing command-line tools. The control panel starts it in touchscreen
mode according to `keyboard=auto|always|off`, and closes it on Stop or driver
exit. It adds no Python packages. Its binary, module cache and native test
artifacts remain in ignored `.build/`.

Automatic mode recognises text field, text area and combo box roles in the
frontmost app. It queries role, element identity and bounds only, not field
values, password text, clipboard data or physical keystrokes. A nonactivating
floating panel sends short keyboard event pairs to the existing focused app.
Keyboard appearance is debounced. Hiding requires two seconds of continuous
non-text focus; missing AX responses reset that interval. Pointer presence on
the keyboard keeps it visible, with a three-second grace period after leaving.
Hide suppresses reopening until focus changes. When the panel opens, small
fields covered by the default bottom position cause it to move to the top.
It then keeps its position throughout that editing session, even when an app
refreshes its AX elements. It can be moved using the dedicated middle header handle,
and resized manually. Key surfaces cannot drag the window. Button labels define
an explicit rectangular hit shape across the full visible key, including padding.

The pointer driver recognises both the keyboard surface and individual key
rectangles. It accepts one finger per typing gesture, ignoring secondary blobs.
A key needs at least three matching fresh readings and 70% of the first five
samples; missed frames reset unconfirmed samples. It clicks the confirmed key's
centre on release, without drags or scrolling. A 140 ms interval rejects release
echoes; deliberate separate taps can still type double letters. Uncertain taps
produce no character. Pending taps are cancelled on physical mouse takeover,
suspension, shutdown, or hidden/moved key geometry. Elsewhere, touchscreen
movement starts dragging after 24 display points of travel.
The default panel content is larger (up to 1800 by 466 display points) with
72-point-high keys to suit the coarse sensor grid. Its key geometry uses the
window's content layout rectangle, excluding the titlebar, and rounds bounds
to display points to avoid subpixel layout jitter.
The helper publishes only its PID, timestamp and region bounds in ignored
`.build/touch-keyboard.json`; hidden/exited helpers remove their file, and the
driver ignores dead processes or geometry older than three seconds.

The initial keyboard is basic English QWERTY with numbers, punctuation, modifiers
and navigation/editing keys. It does not turn macOS into iPadOS or provide
predictive text, all international layouts, secure-login support, or native
system-wide touch gestures. Apps with custom/inaccessible text controls may
need Always visible mode. The built-in macOS Accessibility Keyboard was
investigated but could not be cleanly controlled through legacy palette or
hide/unhide APIs here; it is not the automatic helper.

The Swift policy self-test passed. In a controlled native test editor, focusing
the text box showed the panel, pressing its 'a' and Delete buttons inserted and
removed the test character, and focusing a non-text button hid the panel. The
floating panel did not become the active app. No existing document was edited
in that test. The updated Python suite has 79 tests, including split contacts,
release echoes, intentional double letters, unstable/short contacts, cancellation
and stale geometry. A separate native mouse-event test
confirmed that all four corners of Shift (three points inside its bounds) accept
taps, and Shift/Caps still work with 70 pixels of contact movement without
moving the panel. That test sent no text to user apps. Physical sensor
targeting and typing still need user acceptance.
The real controller also passed Start/Stop with both children, manual Show/Hide
without stopping the USB driver, and a final restart in touchscreen mode with
the Automatic helper ready. The built-in keyboard enabled during compatibility
testing was turned off again through its settings toggle to avoid duplicate
panels. System volume control for the TV's digital audio output is separate
from the touchscreen driver.

Using the normal mouse cancels sensor control when its cursor location diverges
from recent synthesized positions by more than 18 display points. A held
synthetic button is released at the actual cursor position, avoiding a warp
back to the sensor. Input resumes after all fingers lift and a short pause.
Position jumps above 7.5% per frame are re-anchored in relative/scroll modes.
USB read timeouts release a held button and suspend the current gesture.

`--responsive` applies runtime smoothing 0.1 (local previous value 0.35), dead
zone 0.001, release delay 3 frames (previously 6), press confirmation 2, extra
finger confirmation 3 and finger separation 2 cells. The temporal median stays
at the saved value to retain noise filtering. The profile does not overwrite
saved geometry or base detection settings. Weak resting-finger sensing remains
an unresolved hardware limitation, so a long drag can still break up.

## Calibration changes

The original fit could save singular/poor data and could include tracks from
before calibration started. The port resets tracks when entering/leaving raw
mode, bypasses smoothing/dead zone for calibration samples, uses normalised DLT,
rejects non-finite/degenerate correspondences and blocks saving when fit error
exceeds 4% of the screen or a perspective horizon crosses the sensor rectangle.
The browser requests full screen during the click gesture, before a network
await; leaving full screen cancels an active calibration. Targets must span the
same display region that the pointer will address.

The reported residuals describe the samples used for fitting, not independent
accuracy measurements. Test fresh taps after saving, including near the edges.
The 63 × 64 sensor grid, noisy cells, false touches and weak stationary-finger
signal still limit accuracy. No per-machine calibration is committed.

Live testing also exposed false taps automatically advancing calibration. The
revised flow requires Space to arm each target for eight seconds and Enter to
confirm its two samples. Unarmed input cannot collect samples, and two samples
cannot advance a target without confirmation. The collector handles a complete
press-to-release episode once per frame, requires a 0.4-second quiet interval,
rejects overlapping fingers, movement above 6% of the sensor range and episodes
longer than 1.5 seconds. Calibration tracks require at least three consecutive
detections; everyday tracking settings are unchanged. Noise within an armed
window can still resemble a tap, so users must discard samples counted before
they touched rather than confirm them. The previously bad live fit was rejected
and never saved.

## Live detection fixes

### Idle reliability checks, 17 December 2026

A 600.11-second hands-off diagnostic recorded 31,691 post-baseline frames,
3,740 contacts and 1,263 interference frames, with no USB timeouts or reconnects.
No desktop events were sent. Replaying those contacts through the previous
backend yielded 299 mouse presses and 10,499 scroll updates. Stable-tap checks
alone reduced presses to 28 but did not fix scrolling. Adding interference
quarantine reduced the replay to 10 presses and six scroll updates, then kept
output suspended as activity continued. That recording remains unsuitable for
unattended input; these filters are not proof that all noise is removed.

A fresh baseline after warm-up recorded four contacts in 120.028 seconds, with
no interference frames/timeouts. The previous backend would emit four clicks;
the revised backend emitted zero simulated clicks, drags or scrolls. The
recordings contain sensor coordinates only and stay in ignored `.build/`.

Mac startup now settles the temporal filter for half a second and requires eight
quiet seconds after baseline calibration, before enabling desktop input. Any
confirmed touch, held contact, rejected frame or insufficient stream fails the
check; input stays off. Debug mode and Linux are unchanged. Advanced CLI testing
can explicitly use `--idle-check 0`; the controller uses the checked default.
Allow roughly 12 seconds hands off after Start.

Ordinary touchscreen taps require three fresh positions within 48 display
points of their median and click on release, for episodes lasting 40 ms–1.2 s.
Short pulses, unstable contacts, long stationary spots and 120 ms release echoes
are ignored. Deliberate movement beyond 24 points starts a confirmed drag;
active drags are not limited by the tap timeout. Three simultaneous fresh blobs
or frame interference pause Mac input until a full second without contacts.
This backend does not provide three-finger gestures. Live counters report
emitted mouse presses, releases, drags, scrolling and noise pauses every 15 s.

The updated regression suite has 79 checks, including startup fail-closed
behaviour, missing/insufficient sensor frames, pending-tap cancellation and
noise quarantine. Original tap-map captures still peak at (29,32) and (4,62).
Physical acceptance of the new ordinary tap/drag timing remains necessary.

`Start MTouch2.command` provides a Finder launcher after setup. It reuses an
existing controller or starts it in a terminal; no login service is installed.

Hardware testing exposed five long-lived edge detections occupying all tracker
slots. Baseline adaptation previously stopped across the whole sensor whenever
any blob was present, so drift could accumulate elsewhere. It now continues
outside accepted touch regions; isolated rejected spikes still adapt as before.
Active drawing trails survive history pruning, all current fingers are rendered,
and both visualisations appear above the controls. The UI distinguishes total
touch starts from currently active fingers.

Local diagnostic tuning uses a 2-second stuck-spot timeout, shorter releases,
and less position smoothing. These values live only in ignored `settings.json`;
the default detection settings remain unchanged. A stuck-spot timeout also
absorbs a genuine stationary signal after that duration, so it is a noise
diagnostic tradeoff rather than a solution for sustained contact.

After the fixes the supplied idle recording produced zero starts with both
default and local diagnostic tuning. Recorded centre and corner taps were still
detected. This is not a measurement of real-world false positives or accuracy;
the precision of live detections remains unmeasured. Thirty-nine regression
tests and a JavaScript rendering check for simultaneous finger markers passed.

## Validation on this Mac (2026-12-16)

- Apple M2/arm64, macOS 26.3.1; Python 3.11, NumPy 1.26.1, PyUSB 1.3.1 and
  Homebrew libusb available in the test environment.
- Read-only native checks found display 1 (1440 × 900 built-in) and display 2
  (1920 × 1080 external, origin −222, −1080). IDs may change.
- Accessibility was initially off. After the user enabled Visual Studio Code,
  CoreGraphics confirmed pointer posting permission. A valid calibration is saved
  locally. The first 30-second native driver run exited normally with zero
  presses, so it posted no pointer events. A longer test posted clicks/drags,
  and the user confirmed it works. They also reported the cursor being pulled
  left, lag, imperfect following and missing scrolling. Repeated edge presses
  in the log motivated the handoff and input-mode changes above.
- After connecting the hardware, PyUSB enumerated `0547:2001`, successfully
  claimed the controller and read sensor frames on macOS. A 30-second debug
  run completed baseline calibration and exited normally. The live demo then
  reported 57.2 frames/s, 1,590 masked cells and no detections in its initial
  14 seconds. USB reading and intentional taps/drags on this Mac are confirmed;
  quantified accuracy and the new gesture modes still need validation.
- Regression tests cover perspective/affine recovery, unseen points, invalid
  fits, tap agreement, raw tracking, pointer ownership, display mapping and
  cleanup, USB claiming cleanup and bounded USB timeouts. Existing tap recordings
  still localise to (29, 32) and (4, 62).
- HTTP simulation completed all 18 calibration taps and nine explicit target
  confirmations, recovered the known
  perspective matrix within 0.015 per coefficient, and saved/reloaded it in the
  simulator's temporary directory. Maximum fit residual was 0.001253 (0.13%
  of the screen). Real installation settings were untouched.
- The installed SDK signatures and real CoreGraphics calls successfully read
  the current cursor and constructed a pixel scroll event, which was released
  without posting during that API check. Gesture tests mock native output.
- The real control panel rejected a start without its page token, launched
  trackpad mode with the responsive profile, stopped the child and released
  USB, then successfully started it again on display 2. The new modes still
  need the user's physical feedback on cursor feel and browser scrolling.

## Hardware acceptance sequence

1. Connect USB + video; run the bounded `--debug --seconds 20` check. Verify
   baseline completes and firm taps produce press/release events.
2. Run the demo, measure hands-off false detections, then touch strength. Tune
   threshold before pointer output. Keep the first two seconds hands off.
3. Calibrate in full screen on the touchscreen, save an accepted fit and check
   fresh taps at centre, corners and edges. Use the same flip settings.
4. Stop the demo. Grant Accessibility to the terminal/Python process, list
   displays, and run `--display ID`. Verify tap, drag, lift, extra-finger
   behaviour and Ctrl+C release. Desktop input is still experimental.
5. For missing sustained contact, obtain the original vendor Windows driver
   files or a USBPcap trace for analysis. Do not guess device start commands.

## References

- [PyUSB platform/backend information](https://github.com/pyusb/pyusb)
- [libusb supported platforms](https://github.com/libusb/libusb/wiki)
- [Apple: CGEvent mouse creation](https://developer.apple.com/documentation/coregraphics/cgevent/init(mousesource:mousetype:mousecursorposition:mousebutton:))
- [Apple: event posting permission check](https://developer.apple.com/documentation/coregraphics/cgpreflightposteventaccess())
- [Apple: pixel scroll events](https://developer.apple.com/documentation/coregraphics/cgscrolleventunit?language=objc)
- [Apple: non-variadic scroll event creation](https://developer.apple.com/documentation/coregraphics/cgevent/init%28scrollwheelevent2source%3Aunits%3Awheelcount%3Awheel1%3Awheel2%3Awheel3%3A%29?language=objc)

The ctypes signatures were also checked against the installed macOS SDK's
`CGEvent.h` and `CGDirectDisplay.h`.
