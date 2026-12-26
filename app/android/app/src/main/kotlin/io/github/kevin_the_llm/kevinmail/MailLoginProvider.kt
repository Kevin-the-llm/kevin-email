package io.github.kevin_the_llm.kevinmail

import android.content.Context
import io.github.kevin_the_llm.sharedlogin.LoginProvider

/** Lets the other Kevin apps on this phone use this app's login (lib/main.dart). */
class MailLoginProvider : LoginProvider() {
    override fun startEngine(context: Context) {
        MailEngine.get(context)
    }
}
