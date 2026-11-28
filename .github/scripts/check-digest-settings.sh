#!/usr/bin/env bash
set -euo pipefail

: "${EMAIL_FROM:?Set EMAIL_FROM for the digest workflow}"
: "${EMAIL_TO:?Set EMAIL_TO for the digest workflow}"
: "${SMTP_PASSWORD:?Set the SMTP_PASSWORD repository secret}"
: "${SUPABASE_DB_URL:?Set the SUPABASE_DB_URL repository secret to the Supabase Session pooler connection string}"
