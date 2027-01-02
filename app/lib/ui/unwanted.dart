// Blocking a sender and unsubscribing, as the thread, the list and the
// Subscriptions page do it, and the small pieces their screens share.
import 'package:flutter/material.dart';

import '../data/mail_api.dart';
import '../data/models.dart';
import 'links.dart';
import 'look.dart';
import 'widgets.dart';

/// Sends the sender's new mail to Kevin/Spam, with an Undo. [onChanged] runs
/// after the block and after its Undo.
Future<void> blockSender(BuildContext context, MailApi api, Address sender, {VoidCallback? onChanged}) async {
  final isDone = await guarded(context, () async {
    await api.setBlocked(sender.email, isBlocked: true);
    return true;
  });
  if (isDone == null) return;
  onChanged?.call();
  if (!context.mounted) return;
  say(
    context,
    'Blocked ${sender.shown}. Their new mail goes to Kevin/Spam.',
    action: 'Undo',
    onAction: safeUndo(context, () => api.setBlocked(sender.email, isBlocked: false), then: onChanged),
  );
}

/// Lets the sender's new mail into the inbox again.
Future<void> unblockSender(BuildContext context, MailApi api, Address sender, {VoidCallback? onChanged}) async {
  final isDone = await guarded(context, () async {
    await api.setBlocked(sender.email, isBlocked: false);
    return true;
  });
  if (isDone == null) return;
  onChanged?.call();
  if (context.mounted) say(context, 'Unblocked ${sender.shown}');
}

/// Asks the person, then has home ask the sender to stop. A sender that wants
/// the person on its website gets a question about that page instead.
/// [knownPage] is the page to offer when home is too old to ask.
Future<void> unsubscribeFrom(
  BuildContext context,
  MailApi api, {
  required String accountId,
  required Address sender,
  Uri? knownPage,
  VoidCallback? onChanged,
}) async {
  if (!await _isSureToUnsubscribe(context, sender) || !context.mounted) return;
  void block() {
    if (context.mounted) blockSender(context, api, sender, onChanged: onChanged);
  }

  say(context, 'Unsubscribing…', duration: const Duration(seconds: 30));
  final String? website;
  try {
    website = await api.unsubscribe(accountId, sender.email);
  } on MailRefused catch (refusal) {
    if (context.mounted) say(context, refusal.message, action: 'Block', onAction: block);
    return;
  } on NotBuiltYet {
    if (!context.mounted) return;
    if (knownPage == null) {
      say(context, 'Your home server needs an update before it can unsubscribe.');
      return;
    }
    await _offerWebsite(context, sender, knownPage, onBlock: block);
    return;
  } on SignInAgain {
    if (context.mounted) SignInNeeded.of(context)?.call();
    return;
  } catch (_) {
    if (context.mounted) say(context, "Can't reach home right now. Try again in a moment.");
    return;
  }
  if (website == null) {
    onChanged?.call();
    if (context.mounted) say(context, 'Unsubscribed from ${sender.shown}');
    return;
  }
  final page = webLink(website);
  if (page != null && context.mounted) await _offerWebsite(context, sender, page, onBlock: block);
}

Future<bool> _isSureToUnsubscribe(BuildContext context, Address sender) async {
  final isSure = await showDialog<bool>(
    context: context,
    builder: (dialog) => AlertDialog(
      title: Text('Unsubscribe from ${sender.shown}?'),
      content: const Text('Home asks them to take you off their list. Newsletters they still send go to Kevin/Spam.'),
      actions: [
        TextButton(onPressed: () => Navigator.pop(dialog, false), child: const Text('Cancel')),
        FilledButton(onPressed: () => Navigator.pop(dialog, true), child: const Text('Unsubscribe')),
      ],
    ),
  );
  return isSure ?? false;
}

/// Shows the page where the person has to unsubscribe, or lets them block instead.
Future<void> _offerWebsite(BuildContext context, Address sender, Uri page, {required VoidCallback onBlock}) async {
  ScaffoldMessenger.maybeOf(context)?.hideCurrentSnackBar();
  String? warning;
  if (siteOf(page.host) != siteOf(sender.email)) {
    warning = "That isn't the sender's site (${siteOf(sender.email)}). Only go on if you expected this.";
  }
  await askThenOpen(
    context,
    title: 'Unsubscribe on their website',
    link: page,
    warning: warning,
    other: OtherChoice('Block instead', onBlock),
  );
}

/// Says in a thread that its sender is blocked, with the way back.
class BlockedNote extends StatelessWidget {
  const BlockedNote({super.key, required this.sender, required this.onUnblock});
  final Address sender;
  final VoidCallback onUnblock;

  @override
  Widget build(BuildContext context) {
    final color = context.mail.chipInk;
    return Row(
      children: [
        Icon(Icons.block, size: 15, color: color),
        const SizedBox(width: 4),
        Flexible(
          child: Text(
            'You blocked ${sender.shown}',
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: TextStyle(fontSize: 13, fontWeight: FontWeight.w700, color: color),
          ),
        ),
        TextButton(onPressed: onUnblock, child: const Text('Unblock')),
      ],
    );
  }
}

/// The name of a screen, with a back button where there is a way back.
class ScreenTitle extends StatelessWidget {
  const ScreenTitle(this.title, {super.key, this.onBack});
  final String title;
  final VoidCallback? onBack;

  @override
  Widget build(BuildContext context) => SizedBox(
    height: 56,
    child: Row(
      children: [
        if (onBack != null) BackButton(onPressed: onBack) else const SizedBox(width: 16),
        Semantics(
          header: true,
          child: Text(
            title,
            style: TextStyle(fontSize: 21, fontWeight: FontWeight.w800, color: context.mail.ink),
          ),
        ),
      ],
    ),
  );
}

/// What a list says when it has nothing to show.
class EmptyNote extends StatelessWidget {
  const EmptyNote(this.words, {super.key});
  final String words;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.all(40),
    child: Text(
      words,
      textAlign: TextAlign.center,
      style: TextStyle(color: context.mail.soft, fontWeight: FontWeight.w700),
    ),
  );
}

const needsNewerHome = 'Your home server needs an update before it can show this.';
