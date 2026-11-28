#!/usr/bin/env bash

# Source this file so both jobs use the account that owns SMTP_PASSWORD.
export EMAIL_FROM='s.oza0207@gmail.com'

: "${EMAIL_TO:?Set EMAIL_TO for the digest workflow}"
: "${SMTP_PASSWORD:?Set the SMTP_PASSWORD repository secret}"
: "${SUPABASE_DB_URL:?Set the SUPABASE_DB_URL repository secret to the Supabase Session pooler connection string}"
