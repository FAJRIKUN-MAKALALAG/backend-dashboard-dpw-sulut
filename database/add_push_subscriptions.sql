-- Menambah tabel push_subscriptions untuk notifikasi Web Push (PWA) chat 1-on-1.
-- Aman dijalankan berulang (idempotent): tidak menghapus / mengubah data yang ada.
-- Jalankan di PostgreSQL / Supabase SQL Editor jika tidak mengandalkan auto-create saat startup backend.

CREATE TABLE IF NOT EXISTS public.push_subscriptions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_key VARCHAR(120) NOT NULL,
    user_id VARCHAR(100),
    endpoint TEXT NOT NULL UNIQUE,
    p256dh TEXT NOT NULL,
    auth VARCHAR(255) NOT NULL,
    user_agent VARCHAR(255),
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_push_subscriptions_user_key ON public.push_subscriptions (user_key);
CREATE INDEX IF NOT EXISTS ix_push_subscriptions_user_id ON public.push_subscriptions (user_id);
