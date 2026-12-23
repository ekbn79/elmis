#!/usr/bin/env bash
# Runs once when the codespace is created: install, build the web client, load demo data.
set -euo pipefail
cd "$(dirname "$0")/.."

pip install --quiet -r backend/requirements.txt
(cd web && npm ci --no-audit --no-fund && npm run build)

# Secrets for this codespace only (kept outside the repository)
if [[ ! -f ~/.openhealth-env ]]; then
  {
    echo "export JWT_SECRET=$(openssl rand -hex 32)"
    echo "export CHAIN_SALT=$(openssl rand -hex 32)"
  } > ~/.openhealth-env
  chmod 600 ~/.openhealth-env
fi

(cd backend && python -m app.seed)
echo "Setup complete."
