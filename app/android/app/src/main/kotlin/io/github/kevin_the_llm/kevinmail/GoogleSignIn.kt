package io.github.kevin_the_llm.kevinmail

import android.app.Activity
import android.content.Context
import android.content.Intent
import com.google.android.gms.auth.api.identity.AuthorizationRequest
import com.google.android.gms.auth.api.identity.AuthorizationResult
import com.google.android.gms.auth.api.identity.Identity
import com.google.android.gms.common.api.ApiException
import com.google.android.gms.common.api.CommonStatusCodes
import com.google.android.gms.common.api.Scope

/**
 * Asks Google Play services for a one-time code for the person's mail and contacts. Only the home
 * server can use the code, together with its own secret, so there is no secret in here.
 */
class GoogleSignIn(private val context: Context) {
    /** What a caller hears: a code, or null when the person said no. */
    interface Listener {
        fun onCode(code: String?)

        fun onFailure(error: Exception)
    }

    /** Waits for Google's window. */
    private var waiting: Listener? = null

    /** Gets a code for the server whose client at Google is [clientId]. */
    fun askForCode(activity: Activity, clientId: String, listener: Listener) {
        // Google gives the server a lasting key only when the person is asked again.
        val alwaysAsk = true
        val request = AuthorizationRequest.builder()
            .setRequestedScopes(listOf(Scope("openid"), Scope("email"), Scope(MAIL), Scope(CONTACTS)))
            .requestOfflineAccess(clientId, alwaysAsk)
            .build()
        Identity.getAuthorizationClient(activity).authorize(request)
            .addOnSuccessListener { result -> answerOrAsk(activity, result, listener) }
            .addOnFailureListener { error -> listener.onFailure(error) }
    }

    private fun answerOrAsk(activity: Activity, result: AuthorizationResult, listener: Listener) {
        val question = result.pendingIntent
        if (!result.hasResolution() || question == null) {
            listener.onCode(result.serverAuthCode)
            return
        }
        waiting?.onCode(null)
        waiting = listener
        try {
            activity.startIntentSenderForResult(question.intentSender, REQUEST, null, 0, 0, 0)
        } catch (error: Exception) {
            waiting = null
            listener.onFailure(error)
        }
    }

    /** What MainActivity hears when Google's window closes. */
    fun onActivityResult(request: Int, data: Intent?) {
        if (request != REQUEST) return
        val listener = waiting ?: return
        waiting = null
        // Going back can close the window without an answer.
        if (data == null) {
            listener.onCode(null)
            return
        }
        try {
            val result = Identity.getAuthorizationClient(context).getAuthorizationResultFromIntent(data)
            listener.onCode(result.serverAuthCode)
        } catch (error: ApiException) {
            if (error.statusCode == CommonStatusCodes.CANCELED) {
                listener.onCode(null)
            } else {
                listener.onFailure(error)
            }
        }
    }

    companion object {
        private const val REQUEST = 43
        private const val MAIL = "https://mail.google.com/"

        /** For the suggestions under To. The mail works without it. */
        private const val CONTACTS = "https://www.googleapis.com/auth/contacts.readonly"
    }
}
