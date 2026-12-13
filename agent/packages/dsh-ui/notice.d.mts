import type {LocalizedText} from './messages.mjs';
export const NOTICE_MESSAGES: Readonly<Record<string,string>>;
export function createTransientNotice(target: HTMLElement, options?: {
  className?: string; errorClassName?: string; closeClassName?: string;
  successMs?: number; errorMs?: number;
  localization?: {
    t(namespace: string,key: string,params?: Record<string,string|number>,fallback?: string): string;
    subscribeLocale(listener: () => void): () => void;
  };
  resolveText?: (value: LocalizedText) => string;
}): {show(value: LocalizedText, failed?: boolean): void;destroy(): void};
