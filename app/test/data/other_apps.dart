import 'package:kevin_shared_login/kevin_shared_login.dart';

LentLogin lentLogin({String token = 'lent-token', String loginId = 'login-1'}) => LentLogin(
  accessToken: token,
  kevinAddress: 'https://kevin.example.com',
  trustsPhoneCas: false,
  loginId: loginId,
);

/// Stands in for the other Kevin apps on the phone.
class FakeOtherApps implements SharedLogin {
  BorrowAnswer answer = const BorrowAnswer.signedOut();
  int waitingChanges = 0;

  /// What this app refused, one for each time that it asked.
  final refusedTokens = <String?>[];
  bool areSignedOut = false;

  /// How this app answers the others.
  late LoginLender lender;

  @override
  Future<BorrowAnswer> borrow({String? refusedToken}) async {
    refusedTokens.add(refusedToken);
    return answer;
  }

  @override
  Future<int> countOtherWaitingChanges() async => waitingChanges;

  @override
  Future<List<String>> signOutOthers() async {
    areSignedOut = true;
    return const [];
  }

  @override
  Future<void> startLending(LoginLender lender) async => this.lender = lender;
}
