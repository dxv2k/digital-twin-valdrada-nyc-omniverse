---
title: "The Omniverse backend (moved)"
---

# The Omniverse backend has moved

The old "System behavior" section was reorganised into the four Divio kinds plus Features. Where this page's content lives now:

- **What the backend is and what it serves:** [The Omniverse renderer](/features/omniverse-renderer)
- **How it is built (Isaac Sim, Kit, Replicator, USD, Fabric):** [Architecture with Isaac Sim, Kit and Replicator](/explanation/omniverse-architecture)
- **Why it is built this way:** [Why the Omniverse backend is built this way](/explanation/omniverse-design)
- **Status, numbers and open risks:** [Omniverse status and open risks](/explanation/omniverse-status-and-risks)
- **Every module, class and flag:** [Omniverse client modules](/reference/omniverse-client) and [Omniverse renderer internals](/reference/omniverse-client-api)
- **How to run it:** [Connect Python to the Omniverse renderer](/how-to/run-omniverse-renderer)

<script setup>
import { onMounted } from 'vue'
onMounted(() => { setTimeout(() => { window.location.replace('/features/omniverse-renderer') }, 4000) })
</script>
