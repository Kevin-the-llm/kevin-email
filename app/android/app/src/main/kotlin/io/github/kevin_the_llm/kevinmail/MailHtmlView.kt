package io.github.kevin_the_llm.kevinmail

import android.content.Context
import android.graphics.Canvas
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
 * door shut: no JavaScript, no network, no files. Its pictures are already
 * data: URLs, so nothing needs to load. A tapped link never opens here: Dart
 * gets its address and asks the person. It also tells Dart the page's height,
 * so the thread scrolls as one list: after every draw where it changed,
 * because the page is often not laid out yet when it finishes loading
 * (contentHeight is still 0 then). A page wider than the view is loaded once
 * more, shrunk to fit, before any height is told.
 */
class MailHtmlView(
    context: Context, viewId: Int, messenger: BinaryMessenger, private val html: String,
) : PlatformView {

    private val channel = MethodChannel(messenger, "$VIEW_TYPE/$viewId")
    private val webView = MeasuredWebView(context)
    private var disposed = false
    private var reportedHeight = 0
    private var shrunk = false
    private var widthSettled = false

    init {
        lockDown(webView.settings)
        webView.isVerticalScrollBarEnabled = false
        webView.webViewClient = LockedClient()
        load(html)
    }

    private fun load(page: String) {
        webView.loadDataWithBaseURL(null, page, "text/html", "utf-8", null)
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
        // Use the page's viewport, which never zooms out (mail_html.dart):
        // a zoomed-out page is taller than the view and the view grows forever.
        settings.useWideViewPort = true
        settings.loadWithOverviewMode = false
    }

    /** Shrinks the page if it is wider than the view, then lets its height be
     * told. Not before: a WebView's page is never shorter than the view, so a
     * height from before the shrink would leave blank space below the mail. */
    private fun settleWidth() {
        if (disposed || widthSettled) return
        if (!hasItsRealWidth() || webView.contentHeight <= 0) {
            webView.postDelayed({ settleWidth() }, LAYOUT_SETTLE_MS)
            return
        }
        val pageWidth = webView.pageWidth()
        if (!shrunk && pageWidth > webView.width) {
            shrunk = true
            load(shrunkPage(webView.width.toFloat() / pageWidth))
            return
        }
        widthSettled = true
        reportHeight()
    }

    /** The page with its body scaled by [zoom]. CSS zoom, not the WebView's:
     * the WebView's makes the page taller than the view, so the view grows
     * forever. */
    private fun shrunkPage(zoom: Float): String {
        return html.replaceFirst("<body>", "<body style=\"zoom: $zoom\">")
    }

    /** Tells Dart the page height when it changed. contentHeight is in CSS
     * pixels, which are Flutter's logical pixels. */
    private fun reportHeight() {
        if (disposed || !widthSettled || !hasItsRealWidth()) return
        val height = webView.contentHeight
        if (height <= 0 || height == reportedHeight) return
        reportedHeight = height
        channel.invokeMethod("height", height.toDouble())
    }

    /** False until the view is in the window with its width. In hybrid
     * composition the page can finish loading before that, laid out a few
     * pixels wide, and that height is many times the real one. */
    private fun hasItsRealWidth(): Boolean {
        return webView.isAttachedToWindow && webView.width > 0
    }

    /** A WebView that measures its page each time it draws. */
    private inner class MeasuredWebView(context: Context) : WebView(context) {
        /** The page's full width in screen pixels, with what is cut off. */
        fun pageWidth(): Int = computeHorizontalScrollRange()

        override fun onDraw(canvas: Canvas) {
            super.onDraw(canvas)
            reportHeight()
        }
    }

    private inner class LockedClient : WebViewClient() {
        // Always true: the mail view itself never goes anywhere. Only a real
        // tap reaches Dart, so a mail can't ask to open a link by itself.
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            if (request.hasGesture() && !disposed) {
                channel.invokeMethod("link", request.url.toString())
            }
            return true
        }

        // Behind blockNetworkLoads: anything but a data: URL gets an empty answer.
        override fun shouldInterceptRequest(
            view: WebView, request: WebResourceRequest,
        ): WebResourceResponse? {
            if (request.url.scheme == "data") return null
            return WebResourceResponse("text/plain", "utf-8", ByteArrayInputStream(ByteArray(0)))
        }

        override fun onPageFinished(view: WebView, url: String?) {
            // The page is laid out a little after it finishes loading.
            view.postDelayed({ settleWidth() }, LAYOUT_SETTLE_MS)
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
        private const val LAYOUT_SETTLE_MS = 150L
    }
}
