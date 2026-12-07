import type { GiftingActionConfirmation, GiftingActionReceipt } from "@/lib/api/gifting";

export type IntakeRecovery = {
  pending?: GiftingActionConfirmation;
  receipt?: Pick<GiftingActionReceipt, "receipt_id" | "person_id" | "type">;
};

export function intakeRecovery(eventId: number, viewer: string, token: string) {
  const storageKey = `confetti-action-v1:${eventId}`;
  const encoder = new TextEncoder();

  // Derive a tab-recovery key from the existing login and verified viewer.
  // The bearer and the plaintext action are never copied to session storage.
  async function key() {
    const digest = await crypto.subtle.digest(
      "SHA-256", encoder.encode(JSON.stringify([storageKey, viewer, token])),
    );
    return crypto.subtle.importKey("raw", digest, "AES-GCM", false, ["encrypt", "decrypt"]);
  }

  return {
    async load(): Promise<IntakeRecovery> {
      try {
        const stored = sessionStorage.getItem(storageKey);
        if (!stored) return {};
        const bytes = Uint8Array.from(atob(stored), char => char.charCodeAt(0));
        const plain = await crypto.subtle.decrypt(
          { name: "AES-GCM", iv: bytes.subarray(0, 12) }, await key(), bytes.subarray(12),
        );
        return JSON.parse(new TextDecoder().decode(plain));
      } catch {
        return {};
      }
    },
    async save(recovery: IntakeRecovery, isCurrent: () => boolean): Promise<boolean> {
      try {
        let stored = "";
        if (recovery.pending || recovery.receipt) {
          const iv = crypto.getRandomValues(new Uint8Array(12));
          const encrypted = await crypto.subtle.encrypt(
            { name: "AES-GCM", iv }, await key(), encoder.encode(JSON.stringify(recovery)),
          );
          stored = btoa(String.fromCharCode(...iv, ...new Uint8Array(encrypted)));
        }
        if (!isCurrent()) return false;
        if (stored) sessionStorage.setItem(storageKey, stored);
        else sessionStorage.removeItem(storageKey);
        return sessionStorage.getItem(storageKey) === (stored || null);
      } catch {
        return false;
      }
    },
  };
}
