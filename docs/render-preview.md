# Render free preview

This profile deploys the existing Docker application, not a static mockup. It is a preview configuration, not a durable video-processing server. Free Render services sleep, may restart, and have no persistent disk. Restarts/redeploys can erase SQLite accounts, keys saved in Settings, uploads and recordings. Do not move the only copy of media here.

1. In Render, create a Blueprint from the private `HarshXflow69/letsclip` repository. Grant Render access to that repository if it is absent from the picker.
2. Select `main`; Render reads the root `render.yaml`. Keep the Free plan. Set `PEAKCUT_PUBLIC_URL` to the actual HTTPS service URL (for example `https://<assigned-service-name>.onrender.com`). If the assigned name changes, update this value before using sign-in or API forms.
3. Deploy and check `/healthz` returns `{"ok":true}`. Visit `/signup` to create an account. Accounts are enabled so the public URL does not expose the local anonymous owner's administrator access.
4. Accounts created by signup are regular users. Administrator access requires `python -m studio.admin grant <your-email>` on the server. Free Render does not provide a shell, so administrator provisioning and durable account storage need a separate setup before using AI Settings as a hosted personal studio. Do not disable accounts to bypass this.
5. The preview disables the automatic speech-model download and reduces worker counts. It does not disable transcription code paths: requesting captions can still need the speech model and exceed free-instance resources. Rendering and captions have not been benchmarked on a free Render instance.

For a full deployment, choose a suitable persistent server, provide durable `/data`, provision the owner, and configure AI secrets there. Existing local data and keys are not uploaded by this Blueprint.
