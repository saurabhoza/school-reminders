#!/usr/bin/env bash

# Both hosted digests go to the account that owns SMTP_PASSWORD.
export EMAIL_FROM='s.oza0207@gmail.com'
export EMAIL_TO="$EMAIL_FROM"

: "${SMTP_PASSWORD:?Set the SMTP_PASSWORD repository secret}"
: "${SUPABASE_DB_URL:?Set the SUPABASE_DB_URL repository secret to the Supabase Session pooler connection string}"
