import { createElement } from 'react';
import { act, render } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { AuthProvider } from '../context/AuthContext';

vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }) }));
import { readChatEvent, rememberChatEvent } from './chat-event';
import { clearToken, notifyPersonBindingChanged, storeToken } from './storage';

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
});

it('restores the selected event only to the same viewer', () => {
  rememberChatEvent('viewer-one', 17);
  expect(readChatEvent('viewer-two')).toBeUndefined();
  expect(readChatEvent('viewer-one')).toBe(17);
});

it.each([
  () => storeToken('test-session', 60),
  () => clearToken(),
  () => notifyPersonBindingChanged(),
])('clears the event when the signed-in identity changes', (changeIdentity) => {
  rememberChatEvent('viewer-one', 17);
  changeIdentity();
  expect(readChatEvent('viewer-one')).toBeUndefined();
});

it('clears this tab’s selected event when another tab changes accounts', () => {
  const { unmount } = render(createElement(AuthProvider, { children: null }));
  rememberChatEvent('viewer-one', 17);
  act(() => {
    window.dispatchEvent(new StorageEvent('storage', {
      key: 'auth_token',
      storageArea: localStorage,
    }));
  });
  expect(readChatEvent('viewer-one')).toBeUndefined();
  unmount();
});
