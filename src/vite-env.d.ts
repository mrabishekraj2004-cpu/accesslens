/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_ACCESSLENS_DATA_MODE?: string;
  readonly VITE_API_BASE_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
