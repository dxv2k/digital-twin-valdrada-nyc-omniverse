import DefaultTheme from 'vitepress/theme'
import mediumZoom from 'medium-zoom'
import { onMounted, watch, nextTick } from 'vue'
import { useRoute } from 'vitepress'
import './style.css'

// Click any figure to zoom: diagrams carry small text.
export default {
  extends: DefaultTheme,
  setup() {
    const route = useRoute()
    const init = () => mediumZoom('.vp-doc img', { background: 'rgba(0,0,0,.85)', margin: 24 })
    onMounted(init)
    watch(() => route.path, () => nextTick(init))
  }
}
