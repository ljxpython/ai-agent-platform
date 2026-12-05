/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_APP_NAME: string;
  readonly VITE_PLATFORM_API_URL: string;
  readonly VITE_PLATFORM_API_RUNTIME_ENABLED?: string;
  readonly VITE_REQUEST_TIMEOUT_MS: string;
  readonly VITE_DEV_PORT: string;
  readonly VITE_DEV_PROXY_TARGET: string;
  readonly VITE_LANGGRAPH_DEBUG_URL: string;
  readonly VITE_LIGHTRAG_WEBUI_URL?: string;
  readonly VITE_KNOWLEDGE_GATEWAY_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}

declare const __APP_VERSION__: string;

declare module "*.vue" {
  import type { DefineComponent } from "vue";
  const component: DefineComponent<
    Record<string, never>,
    Record<string, never>,
    any
  >;
  export default component;
}
