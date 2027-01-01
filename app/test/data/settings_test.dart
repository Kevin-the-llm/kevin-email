import 'package:flutter_test/flutter_test.dart';
import 'package:kevinmail/data/models.dart';

Map<String, dynamic> settingsJson(Map<String, dynamic> spamFields) => {
      'background_reading': true,
      'briefing': true,
      'briefing_time': '08:00',
      'theme': 'system',
      ...spamFields,
    };

void main() {
  test('spam level comes from the server when it sends one', () {
    final s = Settings.fromJson(settingsJson({'spam_protection': true, 'spam_level': 'strict'}));
    expect(s.spamLevel, 'strict');
  });

  test('an older server only sends the switch', () {
    expect(Settings.fromJson(settingsJson({'spam_protection': true})).spamLevel, 'normal');
    expect(Settings.fromJson(settingsJson({'spam_protection': false})).spamLevel, 'off');
  });

  test('saving sends the level and the switch an older server reads', () {
    final s = Settings.fromJson(settingsJson({'spam_level': 'off', 'spam_protection': false}));
    expect(s.toJson()['spam_level'], 'off');
    expect(s.toJson()['spam_protection'], isFalse);
  });

  test('the nudges switch is sent back only to a server that has it', () {
    final older = Settings.fromJson(settingsJson({'spam_level': 'off'}));
    expect(older.nudges, isNull);
    expect(older.toJson().containsKey('nudges'), isFalse);
    final newer = Settings.fromJson(settingsJson({'spam_level': 'off', 'nudges': false}));
    expect(newer.toJson()['nudges'], isFalse);
  });

  test('phishing level is read and sent back, and an older server means normal', () {
    final s = Settings.fromJson(settingsJson({'spam_level': 'normal', 'phishing_level': 'off'}));
    expect(s.phishingLevel, 'off');
    expect(s.toJson()['phishing_level'], 'off');
    expect(Settings.fromJson(settingsJson({'spam_level': 'off'})).phishingLevel, 'normal');
  });
}
