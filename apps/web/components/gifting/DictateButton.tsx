'use client';

import { useEffect, useRef, useState } from 'react';
import type { RefObject } from 'react';
import { Button } from '@/components/ui/button';

type NativeDictation = { postMessage: (action: 'compose') => Promise<string | null> };

function nativeDictation() {
  return (window as Window & { webkit?: { messageHandlers?: { confettiDictation?: NativeDictation } } })
    .webkit?.messageHandlers?.confettiDictation;
}

export function DictateButton({ composer, isCurrent, onInsert, onError }: {
  composer: RefObject<HTMLTextAreaElement | null>;
  isCurrent: () => boolean;
  onInsert: (text: string) => void;
  onError: (message: string) => void;
}) {
  const [available, setAvailable] = useState(false);
  const [listening, setListening] = useState(false);
  const active = useRef(false);
  const inFlight = useRef(false);

  useEffect(() => {
    active.current = true;
    setAvailable(Boolean(nativeDictation()));
    return () => { active.current = false; };
  }, []);

  async function dictate() {
    const field = composer.current;
    const bridge = nativeDictation();
    if (!field || !bridge || inFlight.current || !isCurrent()) return;
    const original = field.value;
    const start = field.selectionStart;
    const end = field.selectionEnd;
    const canInsert = () => active.current && isCurrent() && field === composer.current &&
      !field.disabled && !field.readOnly && field.value === original;
    inFlight.current = true;
    setListening(true);
    try {
      const text = (await bridge.postMessage('compose'))?.trim();
      if (!text || !canInsert()) return;
      const left = original.slice(0, start);
      const right = original.slice(end);
      const before = left && !/\s$/.test(left) && !/^[,.!?;:]/.test(text) ? ' ' : '';
      const after = right && !/^[\s,.!?;:]/.test(right) ? ' ' : '';
      const insertion = before + text + after;
      onInsert(left + insertion + right);
      requestAnimationFrame(() => {
        if (!active.current || !isCurrent() || field !== composer.current) return;
        field.focus();
        field.setSelectionRange(start + insertion.length, start + insertion.length);
      });
    } catch {
      if (canInsert()) onError('Dictation couldn’t open. Try again or use the keyboard microphone.');
    } finally {
      inFlight.current = false;
      if (active.current) setListening(false);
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
