import { defineConfig } from 'vitepress'
import { withMermaid } from 'vitepress-plugin-mermaid'

// Structure follows https://docs.divio.com/documentation-system/ : tutorials, how-to guides, reference, explanation.
export default withMermaid(defineConfig({
  title: 'Valdrada Developer Docs',
  description: 'Tutorials, how-to guides, reference and explanation for the Valdrada NYC digital twin simulator',
  lang: 'en-US',
  cleanUrls: true,
  // The specs and the reports are read as repository documents from the pages that cite them; they are not site pages.
  srcExclude: ['specs/**', 'reports/**'],
  appearance: 'dark',
  head: [
    ['link', { rel: 'icon', type: 'image/svg+xml', href: '/favicon.svg' }],
    ['meta', { name: 'theme-color', content: '#0b1119' }],
    // the browser chrome follows the site's own light/dark switch (the `dark` class), not the OS preference
    ['script', {}, "(function(){var m=document.querySelector('meta[name=\"theme-color\"]');if(!m)return;var d=document.documentElement;function s(){m.setAttribute('content',d.classList.contains('dark')?'#0b1119':'#ffffff')}new MutationObserver(s).observe(d,{attributes:true,attributeFilter:['class']});s()})()"],
    ['meta', { property: 'og:type', content: 'website' }],
    ['meta', { property: 'og:title', content: 'Valdrada' }],
    ['meta', { property: 'og:description', content: 'A digital twin simulator of New York City, with an Isaac Sim / Omniverse renderer.' }],
  ],
  // Tables sit in a bordered card that scrolls sideways instead of breaking the page (see .vd-table in the theme).
  markdown: {
    // light code theme chosen for >= 4.5:1 token contrast on the page's #f3f5f8 code background
    theme: { light: 'github-light-high-contrast', dark: 'github-dark' },
    config(md) {
      const plain = (tokens, i, options, _env, self) => self.renderToken(tokens, i, options)
      const open = md.renderer.rules.table_open || plain
      const close = md.renderer.rules.table_close || plain
      md.renderer.rules.table_open = (...a) => '<div class="vd-table">' + open(...a)
      md.renderer.rules.table_close = (...a) => close(...a) + '</div>'
    },
  },
  themeConfig: {
    logo: { src: '/logo.svg', alt: '' },
    siteTitle: 'Valdrada',
    socialLinks: [{ icon: 'github', link: 'https://github.com/mkturkcan/valdrada' }],
    footer: {
      message: 'Code MIT, documentation CC BY 4.0, compiled city ODbL 1.0.',
      copyright: 'Data © NYC Open Data, NY State open data and OpenStreetMap contributors.',
    },
    outline: { level: [2, 3], label: 'Table of contents' },
    search: { provider: 'local' },
    nav: [{"text": "Features", "link": "/features/", "activeMatch": "^/features/"}, {"text": "Tutorials", "link": "/tutorials/", "activeMatch": "^/tutorials/"}, {"text": "How-to guides", "link": "/how-to/", "activeMatch": "^/how-to/"}, {"text": "Reference", "link": "/reference/", "activeMatch": "^/reference/"}, {"text": "Explanation", "link": "/explanation/", "activeMatch": "^/explanation/"}, {"text": "Data", "link": "/data/", "activeMatch": "^/data/"}],
    sidebar: {
 "/data/": [
 {
  "text": "Data",
  "items": [
   {
    "text": "Overview",
    "link": "/data/"
   },
   {
    "text": "Data sources and provenance",
    "link": "/data/sources"
   },
   {
    "text": "What we know about each building",
    "link": "/data/building-metadata"
   },
   {
    "text": "Licensing",
    "link": "/data/licensing"
   },
   {
    "text": "Acknowledgements",
    "link": "/data/acknowledgements"
   },
   {
    "text": "Citation",
    "link": "/data/citation"
   }
  ]
 }
],

 "/features/": [
 {
  "text": "Features",
  "items": [
   {
    "text": "Overview",
    "link": "/features/"
   },
   {
    "text": "World and coverage",
    "link": "/features/world-and-coverage"
   },
   {
    "text": "Traffic",
    "link": "/features/traffic"
   },
   {
    "text": "Pedestrians",
    "link": "/features/pedestrians"
   },
   {
    "text": "Traffic signals",
    "link": "/features/traffic-signals"
   },
   {
    "text": "Cameras and sensors",
    "link": "/features/cameras-and-sensors"
   },
   {
    "text": "Depth",
    "link": "/features/depth"
   },
   {
    "text": "Semantic segmentation",
    "link": "/features/semantic-segmentation"
   },
   {
    "text": "Instance segmentation and object labels",
    "link": "/features/instance-segmentation-and-labels"
   },
   {
    "text": "Bounding boxes",
    "link": "/features/bounding-boxes"
   },
   {
    "text": "Weather and time of day",
    "link": "/features/weather-and-time-of-day"
   },
   {
    "text": "Map and routing",
    "link": "/features/map-and-routing"
   },
   {
    "text": "Synchronous mode and ticks",
    "link": "/features/synchronous-mode-and-ticks"
   },
   {
    "text": "Recording takes and datasets",
    "link": "/features/recording"
   },
   {
    "text": "Renderers",
    "link": "/features/renderer-backends"
   },
   {
    "text": "The Omniverse renderer",
    "link": "/features/omniverse-renderer"
   },
   {
    "text": "Ground classes",
    "link": "/features/ground-classes"
   },
   {
    "text": "Spectator and camera control",
    "link": "/features/spectator-and-camera-control"
   },
   {
    "text": "Diagnostics and timing",
    "link": "/features/diagnostics-and-timing"
   },
   {
    "text": "Configuration: flags and environment",
    "link": "/features/configuration"
   }
  ]
 }
],

 "/tutorials/": [
  {
   "text": "Tutorials",
   "items": [
    {
     "text": "Overview",
     "link": "/tutorials/"
    },
    {
     "text": "Your first Omniverse frame",
     "link": "/tutorials/first-frame"
    },
    {
     "text": "See labels and depth in Omniverse",
     "link": "/tutorials/labels-and-depth"
    },
    {
     "text": "Drive a taxi and record data in Omniverse",
     "link": "/tutorials/drive-and-record"
    },
    {
     "text": "Your first radar reading",
     "link": "/tutorials/first-radar-reading"
    }
   ]
  }
 ],
 "/how-to/": [
  {
   "text": "How-to guides",
   "items": [
    {
     "text": "Overview",
     "link": "/how-to/"
    },
    {
     "text": "Connect Python to the Omniverse renderer",
     "link": "/how-to/run-omniverse-renderer"
    },
    {
     "text": "Install and start the simulator",
     "link": "/how-to/install-and-start"
    },
    {
     "text": "Migrate to spatialtwin",
     "link": "/how-to/migrate-to-spatialtwin"
    },
    {
     "text": "How to port a CARLA script to Valdrada",
     "link": "/how-to/port-a-carla-script"
    },
    {
     "text": "Capture rgb, semantic and depth",
     "link": "/how-to/capture-rgb-semantic-depth"
    },
    {
     "text": "Decode segmentation planes",
     "link": "/how-to/decode-segmentation"
    },
    {
     "text": "Get bounding boxes",
     "link": "/how-to/get-bounding-boxes"
    },
    {
     "text": "Find buildings by name and use",
     "link": "/how-to/query-buildings"
    },
    {
     "text": "Render a 2D map",
     "link": "/how-to/render-a-2d-map"
    },
    {
     "text": "Record a dataset",
     "link": "/how-to/record-a-dataset"
    },
    {
     "text": "Run the radio renderer",
     "link": "/how-to/run-the-radio-renderer"
    },
    {
     "text": "Render rays and radio maps",
     "link": "/how-to/render-rays-and-radio-maps"
    },
    {
     "text": "Spawn and drive a vehicle",
     "link": "/how-to/spawn-and-drive-vehicle"
    },
    {
     "text": "Control walkers",
     "link": "/how-to/control-walkers"
    },
    {
     "text": "Move a camera or attach it to an actor",
     "link": "/how-to/move-camera-and-attach"
    },
    {
     "text": "Build the city from source",
     "link": "/how-to/build-from-source"
    },
    {
     "text": "Export the city to USD",
     "link": "/how-to/export-usd"
    },
    {
     "text": "Get the prebuilt USD assets",
     "link": "/how-to/get-the-usd-assets"
    },
    {
     "text": "Get the whole-city USD export",
     "link": "/how-to/get-the-whole-city-usd"
    },
    {
     "text": "Open the city in the Omniverse GUI",
     "link": "/how-to/open-in-omniverse-gui"
    },
    {
     "text": "Run the Omniverse checks",
     "link": "/how-to/run-omniverse-checks"
    },
    {
     "text": "Iterate with the dev-kit session",
     "link": "/how-to/iterate-with-the-dev-kit-session"
    },
    {
     "text": "Choose where ground classes come from",
     "link": "/how-to/choose-ground-class-source"
    },
    {
     "text": "Fix empty semantic captures",
     "link": "/how-to/fix-empty-semantic-captures"
    },
    {
     "text": "Fix Kit hangs or crashes",
     "link": "/how-to/fix-kit-hangs-or-crashes"
    },
    {
     "text": "Fix port and uv errors",
     "link": "/how-to/fix-port-and-uv-errors"
    }
   ]
  }
 ],
 "/reference/": [
  {
   "text": "Reference",
   "items": [
    {
     "text": "Overview",
     "link": "/reference/"
    },
    {
     "text": "Python API: Client and World",
     "link": "/reference/python-api/client-and-world"
    },
    {
     "text": "Python API: Actors",
     "link": "/reference/python-api/actors"
    },
    {
     "text": "Python API: Sensors",
     "link": "/reference/python-api/sensors"
    },
    {
     "text": "Python API: Map",
     "link": "/reference/python-api/map"
    },
    {
     "text": "Python API: Utilities",
     "link": "/reference/python-api/utilities"
    },
    {
     "text": "Command lines and environment",
     "link": "/reference/cli-and-env"
    },
    {
     "text": "Errors",
     "link": "/reference/errors"
    },
    {
     "text": "Wire protocol",
     "link": "/reference/wire-protocol"
    },
    {
     "text": "Render protocol",
     "link": "/reference/render-protocol"
    },
    {
     "text": "Actor track format",
     "link": "/reference/actor-tracks"
    },
    {
     "text": "Semantic classes",
     "link": "/reference/semantic-classes"
    },
    {
     "text": "Instance codes",
     "link": "/reference/instance-codes"
    },
    {
     "text": "UWB radar",
     "link": "/reference/uwb-radar"
    },
    {
     "text": "USD scene layout",
     "link": "/reference/usd-scene-layout"
    },
    {
     "text": "Omniverse client modules",
     "link": "/reference/omniverse-client"
    },
    {
     "text": "Measurements",
     "link": "/reference/measurements"
    },
    {
     "text": "Licensing and data",
     "link": "/reference/licensing-and-data"
    },
    {
     "text": "Glossary",
     "link": "/reference/glossary"
    },
    {
     "text": "Conversion tables",
     "link": "/reference/conversion-tables"
    },
    {
     "text": "CARLA and Valdrada API compared",
     "link": "/reference/carla-vs-valdrada"
    },
    {
     "text": "API on the core and the Omniverse renderer",
     "link": "/reference/api-per-backend"
    },
    {
     "text": "Omniverse renderer internals (valdrada_omni)",
     "link": "/reference/omniverse-client-api"
    }
   ]
  }
 ],
 "/explanation/": [
  {
   "text": "Explanation",
   "items": [
    {
     "text": "Overview",
     "link": "/explanation/"
    },
    {
     "text": "What Valdrada is and why",
     "link": "/explanation/what-and-why"
    },
    {
     "text": "Architecture with Isaac Sim, Kit and Replicator",
     "link": "/explanation/omniverse-architecture"
    },
    {
     "text": "OpenUSD scene, primitives and labels",
     "link": "/explanation/openusd-and-labels"
    },
    {
     "text": "The Python API: design and call flows",
     "link": "/explanation/api-design"
    },
    {
     "text": "Conversion: From Valdrada to USD: overview",
     "link": "/explanation/conversion/overview"
    },
    {
     "text": "Conversion: Coordinate frames and units",
     "link": "/explanation/conversion/coordinate-frames"
    },
    {
     "text": "Conversion: Tile translation",
     "link": "/explanation/conversion/tiles"
    },
    {
     "text": "Conversion: Asset translation",
     "link": "/explanation/conversion/assets"
    },
    {
     "text": "Conversion: Traffic signals",
     "link": "/explanation/conversion/traffic-signals"
    },
    {
     "text": "Conversion: Actors",
     "link": "/explanation/conversion/actors"
    },
    {
     "text": "Conversion: Environment, materials and labels",
     "link": "/explanation/conversion/environment-and-labels"
    },
    {
     "text": "The world model",
     "link": "/explanation/world-model"
    },
    {
     "text": "The simulation core",
     "link": "/explanation/simulation-core"
    },
    {
     "text": "Ticks and time",
     "link": "/explanation/tick-and-time"
    },
    {
     "text": "Actors",
     "link": "/explanation/actors"
    },
    {
     "text": "Streaming and regions",
     "link": "/explanation/streaming"
    },
    {
     "text": "How the whole city loads in Omniverse",
     "link": "/explanation/omniverse-streaming"
    },
    {
     "text": "Ground truth",
     "link": "/explanation/ground-truth"
    },
    {
     "text": "Rendering clients and the alternatives",
     "link": "/explanation/rendering-clients"
    },
    {
     "text": "Why the Omniverse backend is built this way",
     "link": "/explanation/omniverse-design"
    },
    {
     "text": "Omniverse status and open risks",
     "link": "/explanation/omniverse-status-and-risks"
    },
    {
     "text": "How the UWB radar works",
     "link": "/explanation/uwb-radar"
    }
   ]
  }
 ]
}
  }
}))
