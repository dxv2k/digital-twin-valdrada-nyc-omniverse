import DefaultTheme from 'vitepress/theme'
import mediumZoom from 'medium-zoom'
import { onMounted, watch, nextTick } from 'vue'
import { useRoute } from 'vitepress'
import '@fontsource/inter/latin-400.css'
import '@fontsource/inter/latin-500.css'
import '@fontsource/inter/latin-600.css'
import '@fontsource/inter/latin-700.css'
import '@fontsource/inter/latin-800.css'
import '@fontsource/jetbrains-mono/latin-400.css'
import '@fontsource/jetbrains-mono/latin-500.css'
import '@fontsource/jetbrains-mono/latin-700.css'
import './style.css'

// Click any figure to zoom: diagrams carry small text. The home page's logo mark opts out.
export default {
  extends: DefaultTheme,
  setup() {
    const route = useRoute()
    const init = () => mediumZoom('.vp-doc img:not(.no-zoom)', { background: 'rgba(5, 8, 12, .9)', margin: 24 })
    onMounted(init)
    watch(() => route.path, () => nextTick(init))
  }
}
