import type { ChatConfirmation } from '@/lib/api/gifting-chat';

export type ChatRecovery = { pending: ChatConfirmation } | { receiptId: string };

const keyName = 'confetti-chat-recovery-v1';

// Follow the reviewed intake's encrypted, tab-scoped recovery pattern.
export function chatRecovery(viewer: string, token: string) {
  const encoder = new TextEncoder();
  async function key() {
    const digest = await crypto.subtle.digest('SHA-256', encoder.encode(JSON.stringify([keyName, viewer, token])));
    return crypto.subtle.importKey('raw', digest, 'AES-GCM', false, ['encrypt', 'decrypt']);
  }

  return {
    async load(): Promise<ChatRecovery | null> {
      try {
        const stored = sessionStorage.getItem(keyName);
        if (!stored) return null;
        const bytes = Uint8Array.from(atob(stored), char => char.charCodeAt(0));
        const plain = await crypto.subtle.decrypt(
          { name: 'AES-GCM', iv: bytes.subarray(0, 12) }, await key(), bytes.subarray(12),
        );
        return JSON.parse(new TextDecoder().decode(plain));
      } catch {
        return null;
      }
    },
    async save(recovery: ChatRecovery | null, isCurrent: () => boolean): Promise<boolean> {
      try {
        let stored: string | null = null;
        if (recovery) {
          const iv = crypto.getRandomValues(new Uint8Array(12));
          const encrypted = await crypto.subtle.encrypt(
            { name: 'AES-GCM', iv }, await key(), encoder.encode(JSON.stringify(recovery)),
          );
          stored = btoa(String.fromCharCode(...iv, ...new Uint8Array(encrypted)));
        }
        if (!isCurrent()) return false;
        if (stored) sessionStorage.setItem(keyName, stored);
        else sessionStorage.removeItem(keyName);
        return sessionStorage.getItem(keyName) === stored;
      } catch {
        return false;
      }
    },
  };
}
