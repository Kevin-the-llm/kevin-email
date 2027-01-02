// Small pieces every screen shares: Kevin's octopus, avatars, pills, the
// teal Kevin card, dates, and the "Kevin is busy" and sign-in handling.
import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../data/mail_api.dart';
import '../data/models.dart';
import 'look.dart';

/// The clock the screens read. Tests set it so "Yesterday" is stable.
DateTime Function() mailNow = DateTime.now;

/// "9:41 AM" today, "Yesterday", "Dec 3" this year, else "Dec 3, 2025".
String shortDate(DateTime when) {
  final t = when.toLocal();
  final now = mailNow().toLocal();
  final today = DateTime(now.year, now.month, now.day);
  final day = DateTime(t.year, t.month, t.day);
  if (day == today) return clockTime(t);
  if (day == today.subtract(const Duration(days: 1))) return 'Yesterday';
  final md = monthAndDay(t);
  return t.year == now.year ? md : '$md, ${t.year}';
}

/// "Dec 3", for a local time.
String monthAndDay(DateTime time) => '${_months[time.month - 1]} ${time.day}';

/// The day and time in full, for the headers of a forwarded message.
String fullDate(DateTime when) {
  final local = when.toLocal();
  return '${monthAndDay(local)}, ${local.year} at ${clockTime(local)}';
}

String clockTime(DateTime when) {
  final t = when.toLocal();
  final h = t.hour % 12 == 0 ? 12 : t.hour % 12;
  return '$h:${t.minute.toString().padLeft(2, '0')} ${t.hour < 12 ? 'AM' : 'PM'}';
}

/// "08:00" to "8:00 AM".
String briefingClock(String hhmm) {
  final parts = hhmm.split(':');
  final h = int.tryParse(parts.first) ?? 8;
  final m = parts.length > 1 ? int.tryParse(parts[1]) ?? 0 : 0;
  return clockTime(DateTime(2000, 1, 1, h, m));
}

const _months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/// Plain words for each safety signal the server sends.
String signalWords(String signal) => switch (signal) {
  'dmarc_fail' => 'Failed sender check (DMARC)',
  'spf_fail' => 'Failed sender check (SPF)',
  'dkim_fail' => 'Failed sender check (DKIM)',
  'link_mismatch' => "Link doesn't match",
  'first_time_sender' => 'First email from this sender',
  'reply_to_differs' => 'Replies go to a different address',
  'lookalike_domain' => 'Looks like a known site, but isn\'t',
  'injection' => 'Has hidden instructions aimed at Kevin',
  _ => signal.replaceAll('_', ' '),
};

/// Runs [call]; on [KevinBusy] or [SignInAgain] tells the person and returns
/// null, so screens don't each repeat the same catch blocks.
Future<T?> guarded<T>(BuildContext context, Future<T> Function() call, {String? busy}) async {
  try {
    return await call();
  } on KevinBusy {
    if (context.mounted) say(context, busy ?? 'Kevin is busy right now. Try again in a minute.');
  } on SignInAgain {
    if (context.mounted) SignInNeeded.of(context)?.call();
  } on NotBuiltYet {
    if (context.mounted) say(context, 'That is coming later.');
  } on MailRefused catch (e) {
    if (context.mounted) say(context, e.message);
  } catch (_) {
    // Network, TLS or timeout trouble: the call failed, say so plainly.
    if (context.mounted) say(context, "Can't reach home right now. Try again in a moment.");
  }
  return null;
}

/// How long a plain message stays up.
const defaultMessageDuration = Duration(seconds: 4);

/// How long a message with a button, such as Undo, stays up.
const actionMessageDuration = Duration(seconds: 10);

/// The Undo of the message that is up now, for the keyboard.
VoidCallback? _undoOnScreen;

/// Presses the Undo that is on screen, if there is one.
void pressUndo(BuildContext context) {
  final undo = _undoOnScreen;
  if (undo == null) return;
  _undoOnScreen = null;
  ScaffoldMessenger.maybeOf(context)?.hideCurrentSnackBar();
  undo();
}

/// Shows a short message at the bottom of the screen that closes by itself.
void say(BuildContext context, String text, {String? action, VoidCallback? onAction, Duration? duration}) {
  final m = ScaffoldMessenger.maybeOf(context);
  if (m == null) return;
  m.hideCurrentSnackBar();
  final message = m.showSnackBar(
    SnackBar(
      content: Text(text),
      action: action == null ? null : SnackBarAction(label: action, onPressed: onAction ?? () {}),
      duration: duration ?? (action == null ? defaultMessageDuration : actionMessageDuration),
      // Flutter keeps a message with a button up until it is tapped, unless told not to.
      persist: false,
    ),
  );
  final undo = action == 'Undo' ? onAction : null;
  _undoOnScreen = undo;
  message.closed.then((_) {
    if (_undoOnScreen == undo) _undoOnScreen = null;
  });
}

/// An Undo for a snackbar. It may run after its screen has closed, so it
/// keeps the messenger to report a failure, and runs [then] on success.
VoidCallback safeUndo(BuildContext context, Future<Object?> Function() undo, {VoidCallback? then}) {
  final m = ScaffoldMessenger.maybeOf(context);
  return () async {
    try {
      await undo();
      then?.call();
    } catch (_) {
      m?.showSnackBar(const SnackBar(content: Text("Undo didn't work. Can't reach home right now.")));
    }
  };
}

/// What a screen shows until its first answer from home: a spinner, or when
/// that [failed], a way to try again.
class WaitingForHome extends StatelessWidget {
  const WaitingForHome({super.key, required this.failed, required this.onRetry});
  final bool failed;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    final p = context.mail;
    if (!failed) return Center(child: CircularProgressIndicator(color: p.accent));
    return Center(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Text(
            "Can't reach home right now.",
            style: TextStyle(color: p.soft, fontWeight: FontWeight.w700),
          ),
          const SizedBox(height: 8),
          SoftButton(label: 'Try again', onPressed: onRetry),
        ],
      ),
    );
  }
}

/// Lets any screen send the person back to sign-in when the login expired.
class SignInNeeded extends InheritedWidget {
  const SignInNeeded({super.key, required this.onSignInNeeded, required super.child});
  final VoidCallback onSignInNeeded;

  static VoidCallback? of(BuildContext context) =>
      context.dependOnInheritedWidgetOfExactType<SignInNeeded>()?.onSignInNeeded;

  @override
  bool updateShouldNotify(SignInNeeded old) => old.onSignInNeeded != onSignInNeeded;
}

/// The last row of a list that goes on. It asks for the next page as soon as
/// it comes near the screen, and offers a button when that fails. Give each
/// page's row its own key, so the next one asks again.
class LoadMoreRow extends StatefulWidget {
  const LoadMoreRow({super.key, required this.load});

  /// Adds the next page to the list. Returns false when that failed.
  final Future<bool> Function() load;

  @override
  State<LoadMoreRow> createState() => _LoadMoreRowState();
}

class _LoadMoreRowState extends State<LoadMoreRow> {
  bool _failed = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final loaded = await widget.load();
    if (mounted && !loaded) setState(() => _failed = true);
  }

  void _tryAgain() {
    setState(() => _failed = false);
    _load();
  }

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.all(16),
    child: Center(
      child: _failed
          ? SoftButton(label: 'Load more', onPressed: _tryAgain)
          : CircularProgressIndicator(color: context.mail.accent),
    ),
  );
}

/// Adds [next] to [shown], without the threads that are there already: new
/// mail can push a thread from one page to the next.
List<ThreadSummary> withNextPage(List<ThreadSummary> shown, List<ThreadSummary> next) {
  final shownIds = {for (final thread in shown) thread.id};
  return [...shown, ...next.where((thread) => !shownIds.contains(thread.id))];
}

/// One page of a list, after [cursor] or from the top.
typedef ReadPage = Future<ThreadPage> Function(String? cursor);

/// Reads a list again, at least [length] threads long if there are that many,
/// so that the person keeps their place in it.
Future<ThreadPage> readAsFarAs(int length, ReadPage readPage) async {
  var page = await readPage(null);
  var threads = page.threads;
  while (page.nextCursor != null && threads.length < length) {
    page = await readPage(page.nextCursor);
    threads = withNextPage(threads, page.threads);
  }
  return ThreadPage(threads: threads, nextCursor: page.nextCursor);
}

/// Kevin's coral octopus in a circle. Coral in both themes.
class KevinOctopus extends StatelessWidget {
  const KevinOctopus({super.key, this.size = 40});
  final double size;

  @override
  Widget build(BuildContext context) => ExcludeSemantics(
    child: SizedBox.square(
      dimension: size,
      child: CustomPaint(painter: _OctopusPainter()),
    ),
  );
}

class _OctopusPainter extends CustomPainter {
  @override
  void paint(Canvas canvas, Size size) {
    final s = size.width / 44;
    canvas.scale(s);
    canvas.drawCircle(const Offset(22, 22), 22, Paint()..color = MailColors.kevinCoral);
    canvas.translate(6.6, 5.7);
    canvas.scale(1.283);
    final white = Paint()..color = Colors.white;
    canvas.drawCircle(const Offset(12, 9), 6.6, white);
    canvas.drawOval(Rect.fromCenter(center: const Offset(12, 14.6), width: 12.4, height: 6.2), white);
    final eye = Paint()..color = MailColors.kevinCoral;
    canvas.drawOval(Rect.fromCenter(center: const Offset(10.25, 9.7), width: 2.3, height: 2.9), eye);
    canvas.drawOval(Rect.fromCenter(center: const Offset(13.75, 9.7), width: 2.3, height: 2.9), eye);
    final arm = Paint()
      ..color = Colors.white
      ..style = PaintingStyle.stroke
      ..strokeWidth = 2.2
      ..strokeCap = StrokeCap.round;
    for (final (a, c, b) in const [
      (Offset(7.6, 15.6), Offset(5.6, 19.4), Offset(2.9, 18.7)),
      (Offset(10.3, 16.6), Offset(9.6, 20.6), Offset(7.4, 21.4)),
      (Offset(13.7, 16.6), Offset(14.4, 20.6), Offset(16.6, 21.4)),
      (Offset(16.4, 15.6), Offset(18.4, 19.4), Offset(21.1, 18.7)),
    ]) {
      canvas.drawPath(
        Path()
          ..moveTo(a.dx, a.dy)
          ..quadraticBezierTo(c.dx, c.dy, b.dx, b.dy),
        arm,
      );
    }
  }

  @override
  bool shouldRepaint(covariant CustomPainter oldDelegate) => false;
}

const _avatarColors = [
  (Color(0xFFEBDDFF), Color(0xFF4D2A8A)),
  (Color(0xFFCFEBFF), Color(0xFF0B4A75)),
  (Color(0xFFD7F3D0), Color(0xFF22591A)),
  (Color(0xFFFFE7A8), Color(0xFF6B4A00)),
  (Color(0xFFD5ECEA), Color(0xFF1B5059)),
];

/// A round initial, coloured by the address so a sender keeps one colour.
class Avatar extends StatelessWidget {
  const Avatar(this.address, {super.key, this.size = 40, this.phishing = false, this.unverified = false});
  final Address address;
  final double size;
  final bool phishing, unverified;

  @override
  Widget build(BuildContext context) {
    final p = context.mail;
    if (phishing) {
      return _circle(p.danger, Icon(Icons.warning_amber_rounded, color: Colors.white, size: size * 0.55));
    }
    if (unverified) {
      return _circle(
        p.edge,
        Text(
          '?',
          style: TextStyle(fontWeight: FontWeight.w800, color: p.ink),
        ),
      );
    }
    final hash = address.email.codeUnits.fold<int>(0, (a, b) => (a * 31 + b) & 0x7fffffff);
    final (bg, fg) = _avatarColors[hash % _avatarColors.length];
    final letter = address.shown.isEmpty ? '?' : address.shown.characters.first.toUpperCase();
    return _circle(
      bg,
      Text(
        letter,
        style: TextStyle(fontWeight: FontWeight.w800, color: fg, fontSize: size * 0.4),
      ),
    );
  }

  Widget _circle(Color bg, Widget child) => ExcludeSemantics(
    child: Container(
      width: size,
      height: size,
      decoration: BoxDecoration(color: bg, shape: BoxShape.circle),
      alignment: Alignment.center,
      child: child,
    ),
  );
}

enum PillKind { kevin, danger, plain, good }

/// The small rounded label on a row: Kevin's note, a warning, a quick action.
class Pill extends StatelessWidget {
  const Pill(this.text, {super.key, this.kind = PillKind.kevin, this.onTap});
  final String text;
  final PillKind kind;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final p = context.mail;
    final (bg, fg, edge) = switch (kind) {
      PillKind.kevin => (p.chip, p.chipInk, p.edge),
      PillKind.danger => (p.dangerTint, p.dangerInk, p.dangerEdge),
      PillKind.plain => (p.card, p.chipInk, p.edge),
      PillKind.good => (p.goodTint, p.goodInk, p.goodTint),
    };
    final pill = Container(
      padding: EdgeInsets.symmetric(horizontal: 10, vertical: onTap == null ? 2 : 5),
      decoration: BoxDecoration(
        color: bg,
        border: Border.all(color: edge),
        borderRadius: BorderRadius.circular(99),
      ),
      child: Text(
        text,
        style: TextStyle(
          fontSize: 12,
          fontWeight: kind == PillKind.danger ? FontWeight.w800 : FontWeight.w700,
          color: fg,
        ),
      ),
    );
    if (onTap == null) return pill;
    return Semantics(
      button: true,
      child: InkWell(
        borderRadius: BorderRadius.circular(99),
        onTap: onTap,
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: 48, minWidth: 48),
          child: Align(widthFactor: 1, child: pill),
        ),
      ),
    );
  }
}

/// The teal card Kevin speaks in: briefing, summary, answers.
class KevinCard extends StatelessWidget {
  const KevinCard({super.key, required this.child, this.margin = const EdgeInsets.symmetric(horizontal: 12)});
  final Widget child;
  final EdgeInsets margin;

  @override
  Widget build(BuildContext context) {
    final p = context.mail;
    return Container(
      margin: margin,
      padding: const EdgeInsets.fromLTRB(16, 14, 16, 14),
      decoration: BoxDecoration(
        color: p.tint,
        borderRadius: BorderRadius.circular(24),
        border: Border(bottom: BorderSide(color: p.tintEdge, width: 2)),
      ),
      child: child,
    );
  }
}

/// A white card with the soft bottom edge, for messages and settings groups.
class MailCard extends StatelessWidget {
  const MailCard({
    super.key,
    required this.child,
    this.margin = const EdgeInsets.symmetric(horizontal: 12),
    this.padding = const EdgeInsets.fromLTRB(16, 14, 16, 14),
    this.radius = 18,
  });
  final Widget child;
  final EdgeInsets margin, padding;
  final double radius;

  @override
  Widget build(BuildContext context) {
    final p = context.mail;
    return Container(
      margin: margin,
      padding: padding,
      decoration: BoxDecoration(
        color: p.card,
        borderRadius: BorderRadius.circular(radius),
        border: Border(bottom: BorderSide(color: p.edge, width: 2)),
      ),
      child: child,
    );
  }
}

/// A section title such as "Needs you".
class SectionTitle extends StatelessWidget {
  const SectionTitle(this.text, {super.key, this.padding = const EdgeInsets.fromLTRB(16, 12, 16, 2)});
  final String text;
  final EdgeInsets padding;

  @override
  Widget build(BuildContext context) => Padding(
    padding: padding,
    child: Semantics(
      header: true,
      child: Text(
        text,
        style: TextStyle(fontSize: 13, fontWeight: FontWeight.w800, color: context.mail.soft),
      ),
    ),
  );
}

/// The accent pill button (Reply, Send, Write).
class AccentButton extends StatelessWidget {
  const AccentButton({super.key, required this.label, this.icon, required this.onPressed, this.height = 44});
  final String label;
  final IconData? icon;
  final VoidCallback? onPressed;
  final double height;

  @override
  Widget build(BuildContext context) {
    final p = context.mail;
    return FilledButton.icon(
      onPressed: onPressed,
      icon: icon == null ? null : Icon(icon, size: 20),
      label: Text(label, style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 15)),
      style: FilledButton.styleFrom(
        backgroundColor: p.accent,
        foregroundColor: p.onAccent,
        disabledBackgroundColor: p.edge,
        disabledForegroundColor: p.soft,
        minimumSize: Size(44, height),
        padding: const EdgeInsets.symmetric(horizontal: 20),
        shape: const StadiumBorder(),
      ),
    );
  }
}

/// The light chip button (filters, Proofread, Shorter, suggested replies).
class SoftButton extends StatelessWidget {
  const SoftButton({super.key, required this.label, required this.onPressed, this.selected = false, this.icon});
  final String label;
  final VoidCallback? onPressed;
  final bool selected;
  final IconData? icon;

  @override
  Widget build(BuildContext context) {
    final p = context.mail;
    return OutlinedButton.icon(
      onPressed: onPressed,
      icon: icon == null ? null : Icon(icon, size: 18),
      label: Text(label, style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 14)),
      style: OutlinedButton.styleFrom(
        backgroundColor: selected ? p.accent : p.chip,
        foregroundColor: selected ? p.onAccent : p.chipInk,
        side: BorderSide(color: selected ? p.accent : p.tintEdge),
        minimumSize: const Size(44, 44),
        padding: const EdgeInsets.symmetric(horizontal: 16),
        shape: const StadiumBorder(),
      ),
    );
  }
}

/// Kevin's mark on the thread bar: the octopus with a small verdict dot.
class KevinVerdictBadge extends StatelessWidget {
  const KevinVerdictBadge({super.key, required this.mark, this.onPressed});
  final KevinMark mark;
  final VoidCallback? onPressed;

  @override
  Widget build(BuildContext context) {
    final p = context.mail;
    final (color, icon, words) = switch (mark.verdict) {
      Verdict.phishing => (p.danger, Icons.priority_high, 'Kevin flagged this message as phishing'),
      Verdict.spam => (p.danger, Icons.priority_high, 'Kevin marked this as spam'),
      Verdict.checking => (p.soft, Icons.more_horiz, 'Kevin is still checking this'),
      Verdict.none => (p.soft, Icons.remove, 'Kevin has not checked this'),
      Verdict.ok || Verdict.safe => (p.good, Icons.check, 'Kevin checked this thread: looks OK'),
    };
    return IconButton(
      tooltip: '$words. Ask Kevin',
      onPressed: onPressed,
      icon: SizedBox(
        width: 34,
        height: 30,
        child: Stack(
          clipBehavior: Clip.none,
          children: [
            const Positioned(left: 0, top: 0, child: KevinOctopus(size: 28)),
            Positioned(
              right: -2,
              bottom: -2,
              child: Container(
                width: 18,
                height: 18,
                decoration: BoxDecoration(
                  color: color,
                  shape: BoxShape.circle,
                  border: Border.all(color: p.bg, width: 2),
                ),
                child: Icon(icon, size: 10, color: Colors.white),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// A rounded input that looks like the designs' pill fields.
class PillField extends StatelessWidget {
  const PillField({
    super.key,
    required this.hint,
    this.controller,
    this.onSubmitted,
    this.height = 48,
    this.autofocus = false,
  });
  final String hint;
  final TextEditingController? controller;
  final ValueChanged<String>? onSubmitted;
  final double height;
  final bool autofocus;

  @override
  Widget build(BuildContext context) {
    final p = context.mail;
    return Container(
      height: height,
      padding: const EdgeInsets.symmetric(horizontal: 16),
      decoration: BoxDecoration(
        color: p.card,
        border: Border.all(color: p.edge),
        borderRadius: BorderRadius.circular(height / 2),
      ),
      alignment: Alignment.centerLeft,
      child: TextField(
        controller: controller,
        autofocus: autofocus,
        onSubmitted: onSubmitted,
        textInputAction: TextInputAction.send,
        style: TextStyle(fontSize: 15, color: p.ink),
        decoration: InputDecoration(hintText: hint, isCollapsed: true, border: InputBorder.none),
      ),
    );
  }
}

/// Up to [max] of [s], so a long thing never breaks a row.
String clip(String s, [int max = 80]) => s.length <= max ? s : '${s.substring(0, math.max(0, max - 1))}…';

/// Gmail's three dots, which show and hide the message quoted under another.
class QuoteToggle extends StatelessWidget {
  const QuoteToggle({super.key, required this.isShown, required this.onTap});
  final bool isShown;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final colors = context.mail;
    return Align(
      alignment: Alignment.centerLeft,
      child: IconButton(
        tooltip: isShown ? 'Hide quoted text' : 'Show quoted text',
        icon: const Icon(Icons.more_horiz),
        style: IconButton.styleFrom(foregroundColor: colors.chipInk, backgroundColor: colors.chip),
        onPressed: onTap,
      ),
    );
  }
}
