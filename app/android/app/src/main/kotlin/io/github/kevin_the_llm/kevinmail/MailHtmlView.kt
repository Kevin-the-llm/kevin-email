package io.github.kevin_the_llm.kevinmail

import android.content.Context
import android.view.View
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodChannel
import io.flutter.plugin.common.StandardMessageCodec
import io.flutter.plugin.platform.PlatformView
import io.flutter.plugin.platform.PlatformViewFactory
import java.io.ByteArrayInputStream

/**
 * A message's HTML (lib/ui/mail_html.dart), drawn by a WebView with every
 * door shut: no JavaScript, no network, no files, no links. Its pictures are
 * already data: URLs, so nothing needs to load. It tells Dart the page's
 * height, so the thread scrolls as one list.
 */
class MailHtmlView(
    context: Context, viewId: Int, messenger: BinaryMessenger, html: String,
) : PlatformView {

    private val channel = MethodChannel(messenger, "$VIEW_TYPE/$viewId")
    private val webView = WebView(context)
    private var disposed = false

    init {
        lockDown(webView.settings)
        webView.isVerticalScrollBarEnabled = false
        webView.webViewClient = LockedClient()
        webView.loadDataWithBaseURL(null, html, "text/html", "utf-8", null)
    }

    override fun getView(): View = webView

    override fun dispose() {
        disposed = true
        webView.destroy()
    }

    /** Everything off that could run code or reach out. */
    private fun lockDown(settings: WebSettings) {
        settings.javaScriptEnabled = false
        settings.blockNetworkLoads = true
        settings.blockNetworkImage = true
        settings.allowFileAccess = false
        settings.allowContentAccess = false
        settings.setGeolocationEnabled(false)
        settings.setSupportMultipleWindows(false)
        settings.setSupportZoom(false)
    }

    /** contentHeight is in CSS pixels, which are Flutter's logical pixels. */
    private fun reportHeight() {
        if (disposed) return
        channel.invokeMethod("height", webView.contentHeight.toDouble())
    }

    private inner class LockedClient : WebViewClient() {
        // A tap on a link does nothing: the mail view never opens one.
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean = true

        // Behind blockNetworkLoads: anything but a data: URL gets an empty answer.
        override fun shouldInterceptRequest(
            view: WebView, request: WebResourceRequest,
        ): WebResourceResponse? {
            if (request.url.scheme == "data") return null
            return WebResourceResponse("text/plain", "utf-8", ByteArrayInputStream(ByteArray(0)))
        }

        override fun onPageFinished(view: WebView, url: String?) {
            reportHeight()
            // Big pictures can still be laying out; measure again once they are.
            view.postDelayed({ reportHeight() }, LAYOUT_SETTLE_MS)
        }
    }

    /** Makes one view per message; Dart passes the page as "html". */
    class Factory(private val messenger: BinaryMessenger) :
        PlatformViewFactory(StandardMessageCodec.INSTANCE) {

        override fun create(context: Context, viewId: Int, args: Any?): PlatformView {
            val params = args as? Map<*, *>
            val html = params?.get("html") as? String ?: ""
            return MailHtmlView(context, viewId, messenger, html)
        }
    }

    companion object {
        const val VIEW_TYPE = "io.github.kevin_the_llm.kevinmail/mail_html"
        private const val LAYOUT_SETTLE_MS = 300L
    }
}
