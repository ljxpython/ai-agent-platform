import axios from "axios";
import type { AxiosError, InternalAxiosRequestConfig } from "axios";
import { env } from "@/config/env";
import { notifyAccessDenied } from "@/services/auth/access-events";
import {
  extractPlatformHttpError,
  extractUpstreamMeta,
} from "@/utils/http-error";
import { errorRingBuffer } from "@/services/observability/error-buffer";
import {
  getAccessToken,
  getRefreshToken,
  getSessionGeneration,
  isAccessTokenExpiringSoon,
  setTokenSet,
} from "@/services/auth/token";
import {
  handleSessionExpired,
  hasStoredSession,
} from "@/services/auth/session-expiry";
import type { AuthTokenSet } from "@/types/management";

type RetriableRequest = InternalAxiosRequestConfig & {
  _retry?: boolean;
  _sessionGeneration?: number;
};

let refreshPromise: Promise<string> | null = null;
let refreshGeneration = -1;

export const platformApiBaseUrl = env.platformApiUrl;
export const authRefreshPath = "/api/identity/session/refresh";

function mapRefreshPayload(payload: {
  access_token?: string;
  refresh_token?: string;
  token_type?: string;
}): AuthTokenSet {
  return {
    accessToken: payload.access_token || "",
    refreshToken: payload.refresh_token || "",
    tokenType: payload.token_type || "bearer",
  };
}

export async function refreshAccessToken(): Promise<string> {
  const refreshToken = getRefreshToken();
  const generation = getSessionGeneration();
  const hadSession = hasStoredSession();

  if (!refreshToken) {
    if (hadSession) {
      handleSessionExpired();
    }
    return "";
  }

  if (refreshPromise && refreshGeneration === generation) {
    return refreshPromise;
  }

  refreshGeneration = generation;
  const pending = (async () => {
    try {
      const response = await axios.post<{
        access_token: string;
        refresh_token: string;
        token_type?: string;
      }>(
        `${platformApiBaseUrl}${authRefreshPath}`,
        { refresh_token: refreshToken },
        {
          timeout: env.requestTimeoutMs,
          headers: {
            "Content-Type": "application/json",
          },
        },
      );

      const tokenSet = mapRefreshPayload(response.data);
      if (generation !== getSessionGeneration()) return "";
      if (getRefreshToken() !== refreshToken) return getAccessToken();
      setTokenSet(tokenSet);
      return tokenSet.accessToken;
    } catch (cause) {
      const isAuthRejected =
        axios.isAxiosError(cause) &&
        (cause.response?.status === 401 || cause.response?.status === 400);
      if (hadSession && isAuthRejected && getRefreshToken() === refreshToken) {
        handleSessionExpired();
      }
      if (!isAuthRejected && generation === getSessionGeneration()) {
        throw Object.assign(new Error("登录服务暂时无法连接，请稍后重试"), {
          status: 503,
          code: "auth_refresh_unavailable",
        });
      }
      return "";
    } finally {
      if (refreshGeneration === generation) refreshPromise = null;
    }
  })();
  refreshPromise = pending;
  return pending;
}

export async function resolveAuthorizedAccessToken(
  skewSeconds = 30,
): Promise<string> {
  const generation = getSessionGeneration();
  const currentToken = getAccessToken();
  if (currentToken && !isAccessTokenExpiringSoon(currentToken, skewSeconds)) {
    return currentToken;
  }

  if (!getRefreshToken()) {
    return currentToken;
  }

  const refreshedToken = (await refreshAccessToken()).trim();
  if (generation !== getSessionGeneration()) throw new Error("登录会话已变更");
  return refreshedToken || currentToken;
}

function createPlatformHttpClient() {
  const client = axios.create({
    baseURL: platformApiBaseUrl,
    timeout: env.requestTimeoutMs,
    headers: {
      "Content-Type": "application/json",
    },
  });

  client.interceptors.request.use(async (config) => {
    const request = config as RetriableRequest;
    request._sessionGeneration ??= getSessionGeneration();
    if (request._sessionGeneration !== getSessionGeneration())
      throw new Error("登录会话已变更");
    const token = await resolveAuthorizedAccessToken();
    if (token) {
      config.headers.Authorization = `Bearer ${token}`;
    }
    return config;
  });

  client.interceptors.response.use(
    (response) => {
      if (
        (response.config as RetriableRequest)._sessionGeneration !==
        getSessionGeneration()
      ) {
        return Promise.reject(new Error("登录会话已变更"));
      }
      return response;
    },
    async (error: AxiosError) => {
      const originalRequest = error.config as RetriableRequest | undefined;
      if (originalRequest?._sessionGeneration !== getSessionGeneration())
        return Promise.reject(error);

      const extracted = extractPlatformHttpError(error);
      const upstreamMeta = extractUpstreamMeta(extracted.extra);
      const headerReqId =
        (error.response?.headers?.["x-request-id"] as string | undefined) ||
        (error.response?.headers?.["x-correlation-id"] as string | undefined);
      const headerTraceId = error.response?.headers?.["x-trace-id"] as
        | string
        | undefined;
      const effectiveRequestId = extracted.requestId || headerReqId;
      const effectiveTraceId =
        extracted.traceId || headerTraceId || upstreamMeta.upstreamTraceId;

      errorRingBuffer.push({
        type: "http",
        status: extracted.status ?? error.response?.status,
        requestId: effectiveRequestId,
        traceId: effectiveTraceId,
        upstreamStatus: upstreamMeta.upstreamStatus,
        upstreamErrorType: upstreamMeta.upstreamErrorType,
        upstreamStage: upstreamMeta.upstreamStage,
        url: originalRequest?.url,
        method: originalRequest?.method?.toUpperCase(),
        code: extracted.code,
        message: extracted.message,
        detail: extracted.details || extracted.extra,
      });

      const isObservabilityLogsProbe = Boolean(
        originalRequest?.url?.includes("/api/v1/observability/traces/"),
      );
      if (
        error.response?.status === 403 &&
        typeof window !== "undefined" &&
        !isObservabilityLogsProbe
      ) {
        notifyAccessDenied(
          originalRequest?.url || "/",
          originalRequest?.method || "GET",
          originalRequest?.headers?.get("x-project-id") as string | undefined,
          extracted.code,
        );
      }

      if (
        error.response?.status === 401 &&
        originalRequest?._retry &&
        hasStoredSession()
      ) {
        handleSessionExpired();
      }

      if (
        !originalRequest ||
        error.response?.status !== 401 ||
        originalRequest._retry
      ) {
        return Promise.reject(error);
      }

      originalRequest._retry = true;
      const nextToken = await refreshAccessToken();
      if (!nextToken) {
        return Promise.reject(error);
      }

      originalRequest.headers = originalRequest.headers || {};
      originalRequest.headers.Authorization = `Bearer ${nextToken}`;
      return client(originalRequest);
    },
  );

  return client;
}

export const platformHttpClient = createPlatformHttpClient();
