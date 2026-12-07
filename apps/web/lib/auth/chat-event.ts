const KEY = 'confetti-chat-event';

export function readChatEvent(viewer: string): number | undefined {
  try {
    const value = sessionStorage.getItem(KEY);
    if (!value) return;
    const [owner, event] = value.split('/');
    const id = Number(event);
    if (owner === viewer && Number.isSafeInteger(id) && id > 0) return id;
  } catch {
    // The event can still be chosen when tab storage is unavailable.
  }
}

export function rememberChatEvent(viewer: string, event?: number) {
  try {
    if (event === undefined) sessionStorage.removeItem(KEY);
    else sessionStorage.setItem(KEY, `${viewer}/${event}`);
  } catch {
    // The current conversation still works without tab storage.
  }
}

export function clearChatEvent() {
  rememberChatEvent('');
}
