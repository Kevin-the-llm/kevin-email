// The person's settings for the screens that follow them, such as the lists
// (swipes) and the wide layout (keyboard shortcuts).
import 'package:flutter/widgets.dart';

import '../data/models.dart';

class CurrentSettings extends InheritedWidget {
  const CurrentSettings({super.key, required this.settings, required super.child});

  /// Null until home has sent them.
  final Settings? settings;

  static Settings? of(BuildContext context) =>
      context.dependOnInheritedWidgetOfExactType<CurrentSettings>()?.settings;

  @override
  bool updateShouldNotify(CurrentSettings oldWidget) => oldWidget.settings != settings;
}
