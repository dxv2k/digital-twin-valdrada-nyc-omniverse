import { defineConfig } from 'vitepress'
import { withMermaid } from 'vitepress-plugin-mermaid'

// Structure follows https://docs.divio.com/documentation-system/ : tutorials, how-to guides, reference, explanation.
export default withMermaid(defineConfig({
  title: 'Valdrada Developer Docs',
  description: 'Tutorials, how-to guides, reference and explanation for the Valdrada NYC digital twin simulator',
  lang: 'en-US',
  cleanUrls: true,
  themeConfig: {
    search: { provider: 'local' },
    nav: [{"text": "Features", "link": "/features/"}, {"text": "Tutorials", "link": "/tutorials/"}, {"text": "How-to guides", "link": "/how-to/"}, {"text": "Reference", "link": "/reference/"}, {"text": "Explanation", "link": "/explanation/"}],
    sidebar: {
 "/features/": [
 {
  "text": "Features",
  "items": [
   {
    "text": "Features",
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
    "text": "Renderer backends",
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
     "text": "Tutorials",
     "link": "/tutorials/"
    },
    {
     "text": "Your first frame",
     "link": "/tutorials/first-frame"
    },
    {
     "text": "See labels and depth",
     "link": "/tutorials/labels-and-depth"
    },
    {
     "text": "Drive a taxi and record data",
     "link": "/tutorials/drive-and-record"
    },
    {
     "text": "Render a frame in Omniverse",
     "link": "/tutorials/omniverse-frame"
    }
   ]
  }
 ],
 "/how-to/": [
  {
   "text": "How-to guides",
   "items": [
    {
     "text": "How-to guides",
     "link": "/how-to/"
    },
    {
     "text": "Install and start the simulator",
     "link": "/how-to/install-and-start"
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
     "text": "Record a dataset",
     "link": "/how-to/record-a-dataset"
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
     "text": "Open the city in the Omniverse GUI",
     "link": "/how-to/open-in-omniverse-gui"
    },
    {
     "text": "Run the Omniverse renderer",
     "link": "/how-to/run-omniverse-renderer"
    },
    {
     "text": "Run the Omniverse checks",
     "link": "/how-to/run-omniverse-checks"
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
     "text": "Reference",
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
     "text": "API behaviour per backend",
     "link": "/reference/api-per-backend"
    },
    {
     "text": "Omniverse client Python API",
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
     "text": "Explanation",
     "link": "/explanation/"
    },
    {
     "text": "What Valdrada is and why",
     "link": "/explanation/what-and-why"
    },
    {
     "text": "Architecture of the original system",
     "link": "/explanation/original-architecture"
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
    }
   ]
  }
 ]
}
  }
}))
