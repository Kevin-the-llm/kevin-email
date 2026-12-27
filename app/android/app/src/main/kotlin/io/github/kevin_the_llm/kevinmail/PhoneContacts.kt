package io.github.kevin_the_llm.kevinmail

import android.Manifest
import android.app.Activity
import android.content.Context
import android.content.pm.PackageManager
import android.provider.ContactsContract.CommonDataKinds.Email

/**
 * The phone's contacts that have an email address, for the suggestions under To.
 * Google's contacts are among them when the phone syncs them.
 */
class PhoneContacts(private val context: Context) {
    fun mayRead(): Boolean =
        context.checkSelfPermission(Manifest.permission.READ_CONTACTS) == PackageManager.PERMISSION_GRANTED

    /**
     * Asks to read the contacts, once: a person who said no can still allow it in
     * Android's settings. False when they were asked before.
     */
    fun askOnce(screen: Activity): Boolean {
        val asked = context.getSharedPreferences("asked", Context.MODE_PRIVATE)
        if (asked.getBoolean("contacts", false)) return false
        asked.edit().putBoolean("contacts", true).apply()
        screen.requestPermissions(arrayOf(Manifest.permission.READ_CONTACTS), REQUEST)
        return true
    }

    /** Name and address of each contact, favourites first, then by name. */
    fun read(): List<Map<String, String>> {
        val found = mutableListOf<Map<String, String>>()
        val columns = arrayOf(Email.DISPLAY_NAME_PRIMARY, Email.ADDRESS)
        val order = "${Email.STARRED} DESC, ${Email.SORT_KEY_PRIMARY}"
        context.contentResolver.query(Email.CONTENT_URI, columns, null, null, order)?.use { rows ->
            while (rows.moveToNext()) {
                val address = rows.getString(1)?.trim() ?: continue
                if (!looksLikeAddress(address)) continue
                // Android gives the address as the name of a contact without one.
                val name = rows.getString(0)?.trim() ?: ""
                found.add(mapOf("name" to if (name == address) "" else name, "email" to address))
            }
        }
        return found
    }

    /** People also save other words in a contact's email field. */
    private fun looksLikeAddress(text: String): Boolean = ADDRESS.matches(text)

    companion object {
        const val REQUEST = 44

        /** The same rule as the server's (server/kevinmail/api/validate.py). */
        private val ADDRESS = Regex("[^\\s@<>,;\"]+@[^\\s@<>,;\"]+")
    }
}
