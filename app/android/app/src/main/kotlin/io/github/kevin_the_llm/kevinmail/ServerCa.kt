package io.github.kevin_the_llm.kevinmail

import android.content.Context
import java.security.KeyStore
import java.security.cert.X509Certificate
import java.util.Base64

/**
 * The CA certificates the person installed on the phone, for a home server
 * signed by its own CA. Off until the person turns it on at sign-in. Dart
 * then trusts these and nothing else (lib/platform/server_ca.dart).
 */
object ServerCa {
    private const val PREFS = "server_ca"
    private const val USE_PHONE_CAS = "use_phone_cas"

    /** Android lists the certificates a person installed with this prefix. */
    private const val USER_ALIAS = "user:"

    fun usesPhoneCas(context: Context): Boolean =
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean(USE_PHONE_CAS, false)

    fun setUsesPhoneCas(context: Context, on: Boolean) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putBoolean(USE_PHONE_CAS, on).apply()
    }

    /** The CA certificates the person installed in Android's settings. */
    fun phoneCas(): List<X509Certificate> {
        val store = KeyStore.getInstance("AndroidCAStore")
        store.load(null)
        val installed = ArrayList<X509Certificate>()
        for (alias in store.aliases()) {
            if (!alias.startsWith(USER_ALIAS)) continue
            val certificate = store.getCertificate(alias)
            if (certificate is X509Certificate) installed.add(certificate)
        }
        return installed
    }

    /** The certificate as PEM text, the form Dart's SecurityContext reads. */
    fun toPem(certificate: X509Certificate): String {
        val body = Base64.getEncoder().encodeToString(certificate.encoded)
        val lines = StringBuilder("-----BEGIN CERTIFICATE-----\n")
        for (start in body.indices step 64) {
            lines.append(body, start, minOf(start + 64, body.length)).append('\n')
        }
        return lines.append("-----END CERTIFICATE-----\n").toString()
    }

    /** For Dart: the switch, and the phone's CAs as PEM and names when it is on. */
    fun describe(context: Context): Map<String, Any?> {
        val on = usesPhoneCas(context)
        val pems = ArrayList<String>()
        val names = ArrayList<String>()
        if (on) {
            for (certificate in phoneCas()) {
                pems.add(toPem(certificate))
                names.add(certificate.subjectX500Principal.name)
            }
        }
        return mapOf("phoneCas" to on, "pems" to pems, "names" to names)
    }
}
