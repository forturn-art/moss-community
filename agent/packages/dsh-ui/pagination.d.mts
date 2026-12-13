/** Existing public DOM contract; no runtime or paging behavior changes. */
export type PaginationOptions = {
  total?: number;
  page?: number;
  pageSize?: number;
  onPage?: (page: number) => void | Promise<void>;
  onError?: (error: unknown) => void;
  position?: string;
  localization?: {
    t(namespace: string, key: string, params?: Record<string,string|number>, fallback?: string): string;
    subscribeLocale(listener: () => void): () => void;
    formatNumber?(value: number): string;
  };
};
export const PAGINATION_MESSAGES: Readonly<Record<string,string>>;
export function pageWindow(page: number, totalPages: number): Array<number | '…'>;
export function createPagination(options?: PaginationOptions): HTMLElement & {destroy(): void};
