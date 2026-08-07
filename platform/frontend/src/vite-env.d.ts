/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_HIDE_CMW500?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
