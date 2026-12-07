'use client';

import { useLayoutEffect, useRef, useState } from 'react';
import type { RefObject } from 'react';
import { Button } from '@/components/ui/button';

type NativeDictation = {
  compose: (id: string) => Promise<string | null>;
  cancel: (id: string) => void;
};

function nativeDictation() {
  if (typeof window.crypto?.randomUUID !== 'function') return;
  return (window as Window & { confettiDictation?: NativeDictation }).confettiDictation;
}

export function DictateButton({ composer, isCurrent, onInsert, onError }: {
  composer: RefObject<HTMLTextAreaElement | null>;
  isCurrent: () => boolean;
  onInsert: (text: string) => void;
  onError: (message: string) => void;
}) {
  const [available, setAvailable] = useState(false);
  const [listening, setListening] = useState(false);
  const inFlight = useRef<{ id: string; bridge: NativeDictation } | null>(null);
  const focusFrame = useRef<number | null>(null);

  useLayoutEffect(() => {
    setAvailable(Boolean(nativeDictation()));
    setListening(false);
    return () => {
      const request = inFlight.current;
      inFlight.current = null;
      if (request) request.bridge.cancel(request.id);
      if (focusFrame.current !== null) cancelAnimationFrame(focusFrame.current);
      focusFrame.current = null;
    };
  }, []);

  async function dictate() {
    const field = composer.current;
    const bridge = nativeDictation();
    if (!field || !bridge || inFlight.current || !isCurrent() || field.disabled || field.readOnly) return;
    const request = { id: crypto.randomUUID(), bridge };
    const original = field.value;
    const start = field.selectionStart;
    const end = field.selectionEnd;
    const ownsField = () => isCurrent() && field === composer.current && field.isConnected &&
      !field.disabled && !field.readOnly;
    const canInsert = () => inFlight.current === request && ownsField() && field.value === original;
    inFlight.current = request;
    setListening(true);
    try {
      const text = (await bridge.compose(request.id))?.trim();
      if (!text || !canInsert()) return;
      const left = original.slice(0, start);
      const right = original.slice(end);
      const before = left && !/\s$/.test(left) && !/^[,.!?;:]/.test(text) ? ' ' : '';
      const after = right && !/^[\s,.!?;:]/.test(right) ? ' ' : '';
      const insertion = before + text + after;
      const updated = left + insertion + right;
      onInsert(updated);
      if (focusFrame.current !== null) cancelAnimationFrame(focusFrame.current);
      focusFrame.current = requestAnimationFrame(() => {
        focusFrame.current = null;
        if (inFlight.current || !ownsField() || field.value !== updated) return;
        field.focus();
        field.setSelectionRange(start + insertion.length, start + insertion.length);
      });
    } catch {
      if (canInsert()) onError('Dictation couldn’t open. Try again or use the keyboard microphone.');
    } finally {
      if (inFlight.current === request) {
        inFlight.current = null;
        setListening(false);
      }
    }
  }

  if (!available) return null;
  return <Button type="button" variant="outline" aria-label="Dictate message" title="Dictate message"
    disabled={listening} onClick={() => { void dictate(); }}>
    <svg aria-hidden="true" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor"
      strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <rect x="9" y="2" width="6" height="13" rx="3" />
      <path d="M5 10v2a7 7 0 0 0 14 0v-2M12 19v3m-3 0h6" />
    </svg>
  </Button>;
}
