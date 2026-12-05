/**
 * API Client
 *
 * Typed fetch wrapper with automatic auth headers and error handling.
 * Integrates with localStorage for JWT tokens and provides consistent
 * error handling across all API calls.
 */

import { getRecipientPreview } from '@/lib/auth/storage';
import { APIErrorResponse, RequestOptions } from './types';

// Fallback uses external port (8030) for Docker dev environment
const API_BASE = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8030/api/v1';

/**
 * Get JWT token from localStorage
 * Returns null if running on server or token not found
 */
function getAuthToken(): string | null {
  if (typeof window === 'undefined') return null;
  return getRecipientPreview()?.accessToken ?? localStorage.getItem('auth_token');
}

/**
 * Custom error class for API errors
 */
export class ApiError extends Error {
  code: string;
  statusCode: number;
  traceId?: string;

  constructor(code: string, message: string, statusCode: number, traceId?: string) {
    super(message);
    this.name = 'ApiError';
    this.code = code;
    this.statusCode = statusCode;
    this.traceId = traceId;
  }
}

/**
 * API Client class with typed methods
 */
export class ApiClient {
  private baseUrl: string;

  constructor(baseUrl: string = API_BASE) {
    this.baseUrl = baseUrl;
  }

  urlFor(path: string): string {
    return `${this.baseUrl}${path}`;
  }

  /**
   * Make an HTTP request to the API
   */
  async request<T>(
    method: string,
    path: string,
    options: RequestOptions = {}
  ): Promise<T> {
    // Construct URL by concatenating base + path (new URL() doesn't work with base path segments)
    const fullPath = this.urlFor(path);
    const url = new URL(
      fullPath,
      typeof window === 'undefined' ? undefined : window.location.origin
    );

    // Add query parameters
    if (options.params) {
      Object.entries(options.params).forEach(([key, value]) => {
        if (value !== undefined && value !== null) {
          // Handle array parameters - append each value separately
          if (Array.isArray(value)) {
            value.forEach((item) => {
              url.searchParams.append(key, String(item));
            });
          } else {
            url.searchParams.append(key, String(value));
          }
        }
      });
    }

    // Detect if body is FormData
    const isFormData = options.body instanceof FormData;

    const headers: Record<string, string> = {};

    // Only set Content-Type for non-FormData requests
    // (FormData sets its own Content-Type with boundary)
    if (!isFormData) {
      headers['Content-Type'] = 'application/json';
    }

    // Merge custom headers if provided (skip Content-Type for FormData)
    if (options.headers) {
      const customHeaders = new Headers(options.headers);
      customHeaders.forEach((value, key) => {
        // Skip Content-Type for FormData to let browser set it
        if (isFormData && key.toLowerCase() === 'content-type') {
          return;
        }
        headers[key] = value;
      });
    }

    // Add auth header if token exists
    const token = getAuthToken();
    if (token) {
      headers['Authorization'] = `Bearer ${token}`;
    }

    const response = await fetch(url.toString(), {
      method,
      headers,
      cache: 'no-store',
      body: options.body
        ? isFormData
          ? (options.body as FormData)
          : JSON.stringify(options.body)
        : undefined,
    });

    // Handle non-OK responses
    if (!response.ok) {
      const errorData = (await response.json()) as APIErrorResponse;
      throw new ApiError(
        errorData.error?.code ?? 'REQUEST_FAILED',
        errorData.error?.message ?? (typeof errorData.detail === 'string' ? errorData.detail : response.statusText),
        response.status,
        errorData.error?.trace_id
      );
    }

    // Handle 204 No Content
    if (response.status === 204) {
      return undefined as T;
    }

    return response.json();
  }

  /**
   * GET request
   */
  get<T>(path: string, params?: Record<string, any>): Promise<T> {
    return this.request<T>('GET', path, { params });
  }

  /**
   * POST request
   */
  post<T>(path: string, body?: unknown): Promise<T> {
    return this.request<T>('POST', path, { body });
  }

  /**
   * PUT request
   */
  put<T>(path: string, body?: unknown): Promise<T> {
    return this.request<T>('PUT', path, { body });
  }

  /**
   * PATCH request
   */
  patch<T>(path: string, body?: unknown): Promise<T> {
    return this.request<T>('PATCH', path, { body });
  }

  /**
   * DELETE request
   */
  delete<T>(path: string): Promise<T> {
    return this.request<T>('DELETE', path);
  }
}

/**
 * Singleton API client instance
 */
export const apiClient = new ApiClient();
