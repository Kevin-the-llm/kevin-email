// The look of Kevin Email. Same cream, ink and Nunito as kevin-texts, but a
// deep teal accent so it is obvious which app you are in. Kevin's octopus
// stays coral.
//
// Screens read colours with `context.mail` (a MailPalette), so light and
// dark come from one place. The Nunito font is bundled
// (assets/fonts).
import 'package:flutter/material.dart';

/// The light values, kept by name for code that predates MailPalette.
class MailColors {
  static const bg = Color(0xFFFFF6EC); // shared cream
  static const card = Colors.white;
  static const ink = Color(0xFF3B2219);
  static const soft = Color(0xFF7A5A4C);
  static const edge = Color(0xFFEAD9C6);
  static const teal = Color(0xFF17616B); // accent
  static const tealTint = Color(0xFFD5ECEA);
  static const chip = Color(0xFFEAF5F3);
  static const chipInk = Color(0xFF1B5059);
  static const kevinCoral = Color(0xFFB5401F); // Kevin's octopus, only
}

@immutable
class MailPalette extends ThemeExtension<MailPalette> {
  const MailPalette({
    required this.bg,
    required this.card,
    required this.ink,
    required this.soft,
    required this.edge,
    required this.accent,
    required this.onAccent,
    required this.tint,
    required this.tintEdge,
    required this.chip,
    required this.chipInk,
    required this.danger,
    required this.dangerTint,
    required this.dangerInk,
    required this.dangerEdge,
    required this.good,
    required this.goodTint,
    required this.goodInk,
    required this.warnTint,
    required this.warnInk,
  });

  final Color bg, card, ink, soft, edge;
  final Color accent, onAccent, tint, tintEdge, chip, chipInk;
  final Color danger, dangerTint, dangerInk, dangerEdge;
  final Color good, goodTint, goodInk, warnTint, warnInk;

  /// Kevin's octopus is coral in both themes.
  Color get kevin => MailColors.kevinCoral;

  static const light = MailPalette(
    bg: MailColors.bg,
    card: MailColors.card,
    ink: MailColors.ink,
    soft: MailColors.soft,
    edge: MailColors.edge,
    accent: MailColors.teal,
    onAccent: Colors.white,
    tint: MailColors.tealTint,
    tintEdge: Color(0xFFB4D8D5),
    chip: MailColors.chip,
    chipInk: MailColors.chipInk,
    danger: Color(0xFFB3261E),
    dangerTint: Color(0xFFFCE4E1),
    dangerInk: Color(0xFF8C1D18),
    dangerEdge: Color(0xFFF0B8B2),
    good: Color(0xFF2E7D32),
    goodTint: Color(0xFFD7F3D0),
    goodInk: Color(0xFF22591A),
    warnTint: Color(0xFFFFE7A8),
    warnInk: Color(0xFF6B4A00),
  );

  // Warm dark: the cream turns to a deep cocoa, the teal lightens enough to
  // pass 4.5:1 on it, and tints become dark so text stays light.
  static const dark = MailPalette(
    bg: Color(0xFF1D1613),
    card: Color(0xFF2A211C),
    ink: Color(0xFFF6E9DC),
    soft: Color(0xFFCDB5A6),
    edge: Color(0xFF433329),
    accent: Color(0xFF6CC3BC),
    onAccent: Color(0xFF0E2A2D),
    tint: Color(0xFF1E3A3B),
    tintEdge: Color(0xFF2D5455),
    chip: Color(0xFF203433),
    chipInk: Color(0xFFA9E0DC),
    danger: Color(0xFFE5675C),
    dangerTint: Color(0xFF4A1F1B),
    dangerInk: Color(0xFFFFB4AB),
    dangerEdge: Color(0xFF6E2A24),
    good: Color(0xFF66BB6A),
    goodTint: Color(0xFF1F3B1C),
    goodInk: Color(0xFFB7E7AE),
    warnTint: Color(0xFF4A3A10),
    warnInk: Color(0xFFFFDE8A),
  );

  @override
  MailPalette copyWith() => this;

  @override
  MailPalette lerp(ThemeExtension<MailPalette>? other, double t) => other is MailPalette && t >= 0.5 ? other : this;
}

extension MailLook on BuildContext {
  MailPalette get mail => Theme.of(this).extension<MailPalette>() ?? MailPalette.light;
}

const mailFont = 'Nunito';

ThemeData mailTheme([Brightness brightness = Brightness.light]) {
  final p = brightness == Brightness.dark ? MailPalette.dark : MailPalette.light;
  final scheme = ColorScheme.fromSeed(
    seedColor: MailColors.teal,
    brightness: brightness,
    primary: p.accent,
    onPrimary: p.onAccent,
    surface: p.bg,
    onSurface: p.ink,
    error: p.danger,
  );
  final base = ThemeData(
    useMaterial3: true,
    brightness: brightness,
    colorScheme: scheme,
    fontFamily: mailFont,
    scaffoldBackgroundColor: p.bg,
    extensions: [p],
  );
  return base.copyWith(
    textTheme: base.textTheme.apply(bodyColor: p.ink, displayColor: p.ink, fontFamily: mailFont),
    dividerColor: p.edge,
    appBarTheme: AppBarTheme(
      backgroundColor: p.bg,
      foregroundColor: p.ink,
      surfaceTintColor: Colors.transparent,
      elevation: 0,
      titleTextStyle: TextStyle(fontFamily: mailFont, fontSize: 21, fontWeight: FontWeight.w800, color: p.ink),
    ),
    snackBarTheme: SnackBarThemeData(
      behavior: SnackBarBehavior.floating,
      backgroundColor: p.ink,
      contentTextStyle: TextStyle(fontFamily: mailFont, color: p.bg, fontWeight: FontWeight.w600),
      actionTextColor: brightness == Brightness.dark ? MailColors.teal : const Color(0xFFA9E0DC),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
    ),
    switchTheme: SwitchThemeData(
      thumbColor: WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.selected) ? p.onAccent : p.soft),
      trackColor: WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.selected) ? p.accent : p.edge),
    ),
    inputDecorationTheme: InputDecorationTheme(
      hintStyle: TextStyle(color: p.soft),
      border: InputBorder.none,
    ),
    drawerTheme: DrawerThemeData(backgroundColor: p.bg),
  );
}
