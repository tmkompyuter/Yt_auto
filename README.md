# Kripto Shorts ajanı

## Kurulum
1. Dosyaları aynı klasör yapısıyla depoya ekleyin.
2. Google Cloud: YouTube Data API v3'ü açın, OAuth ekranını "In production" yapın, "Web application" türünde istemci oluşturun.
   Yönlendirme adresi: `https://developers.google.com/oauthplayground`
3. OAuth Playground: ayarlardan "Use your own OAuth credentials" seçin, kapsam
   `https://www.googleapis.com/auth/youtube.upload`, sonra refresh token'ı alın.
4. Settings > Secrets and variables > Actions > Secrets:
   `GEMINI_API_KEY`, `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN`
5. Actions > video > Run workflow (deneme açık). `preview` dosyasını indirip izleyin.

## Ayarlar (Variables)
- `PRIVACY`: boşsa `private`. Güvenince `public` yapın.
- `GEMINI_MODEL`: model adı değişirse buradan güncelleyin.

Zamanlanmış çalışmalar gerçek yükleme yapar.
