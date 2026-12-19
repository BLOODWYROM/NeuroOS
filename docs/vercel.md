# Deploy the NeuroOS public website with Vercel CLI

NeuroOS has two separate components:

- **Public website** in `public-site/`: responsive product page, browser-only deterministic sandbox (note, arithmetic, focus mode), and a link to download/install the macOS source beta. It never calls the local agent or sends your commands to a server.
- **Local desktop companion**: Python, Ollama, OS permissions, local account integrations (e.g. Music and WhatsApp), and the control center. It runs on each user's Mac. Vercel's cloud environment is not your Mac, so do not deploy the local server, bind it publicly, or upload credentials, private logs, screenshots, linked sessions, or user files.

## First production deployment

From your local NeuroOS repository, stop any running dashboard if needed and update your desktop branch. Install Node.js if `npm` is missing.

```bash
git pull --ff-only origin neuroos-v1-1-desktop
cd public-site
npx vercel login
npx vercel deploy --prod
```

The login opens an authentication flow for your Vercel account. Select your personal account/scope, create a project (for example `neuroos` if available), choose the current directory (`./`), and retain the default static *Other* framework/build settings. The deployment prints its actual public URL. Use your own Vercel account; do not share a token or credentials.

Deploy later changes from the same `public-site` directory with `npx vercel deploy --prod`. The repository ignores `.vercel/` project linkage. Do not deploy the parent directory: the static subdirectory is the only intended hosted app.

## Preview and local testing

```bash
# From the NeuroOS repository
node --test neuroos_tests/test_public_demo.js
python3 -m http.server 8000 --bind 127.0.0.1 --directory public-site
```

Visit http://127.0.0.1:8000. Try the three preset missions. The sandbox does not control your device, call an LLM, or launch installed apps. For real actions, install the companion and open its local control center at http://127.0.0.1:8767 after launching it.

Vercel CLI can also create a temporary unclaimed deployment with `npx vercel deploy --temporary` in an unlinked directory. Claim that deployment in your Vercel account to keep it; unclaimed deployments expire. For a lasting production site, the authenticated flow above is recommended.
