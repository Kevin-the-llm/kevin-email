{{flutter_js}}
{{flutter_build_config}}

// Fallback fonts (emoji, CJK, Arabic, symbols) come from the mail host itself,
// not fonts.gstatic.com: the page's CSP allows fonts from 'self' only.
// tool/fetch_fallback_fonts.sh puts them in web/fonts/ before the build.
_flutter.loader.load({
  config: {
    fontFallbackBaseUrl: "/fonts/",
  },
});
