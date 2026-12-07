import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import BudgetLayout from '@/app/budgets/layout';
import ChatLayout from '@/app/chat/layout';
import ListsLayout from '@/app/lists/layout';
import { GiftingChat } from '@/components/gifting/GiftingChat';
import { AuthProvider } from '@/lib/context/AuthContext';
import ConnectLayout from '../layout';
import ConnectPage from '../page';

const navigation = vi.hoisted(() => {
  vi.stubEnv('NEXT_PUBLIC_API_URL', '/api/v1');
  return { path: '', push: vi.fn() };
});

vi.mock('next/navigation', () => ({
  usePathname: () => navigation.path,
  useRouter: () => ({ push: navigation.push }),
}));

const paths = {
  '/lists': ListsLayout,
  '/budgets': BudgetLayout,
  '/connect': ConnectLayout,
  '/chat': ChatLayout,
};
type Path = keyof typeof paths;

function EmbeddedRoutes({ entry }: { entry: Path }) {
  const [path, setPath] = useState(entry);
  navigation.path = path;
  const Layout = paths[path];
  return (
    <div onClick={event => {
      if (!(event.target instanceof Element)) return;
      const href = event.target.closest('a')?.getAttribute('href');
      if (!href || !Object.hasOwn(paths, href)) return;
      event.preventDefault();
      setPath(href as Path);
    }}>
      <Layout>
        {path === '/connect' ? <ConnectPage /> : path === '/chat' ? <GiftingChat /> : <h1>{path}</h1>}
      </Layout>
    </div>
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
  navigation.push.mockClear();
});

describe('signed-in embedded web navigation', () => {
  it.each(['/lists', '/budgets'] as const)('connects from %s and reaches chat', async entry => {
    const token = 'synthetic-native-session';
    const code = 'ABCD2345WXYZ';
    const email = 'apple-viewer@example.test';
    // Matches the installed webview's main-frame session bootstrap.
    localStorage.setItem('auth_token', token);
    localStorage.setItem('auth_token_expiry', String(Date.now() + 300_000));
    const fetchApi = vi.fn(async (input: string, options?: RequestInit) => {
      const url = new URL(input, window.location.origin);
      expect(url.origin).toBe(window.location.origin);
      expect(new Headers(options?.headers).get('Authorization')).toBe(`Bearer ${token}`);
      switch (url.pathname) {
        case '/api/v1/auth/me':
          return Response.json({ id: 17, email });
        case '/api/v1/person-bindings':
          return Response.json({
            viewer_person_id: 31,
            can_manage: false,
            accounts: [],
            bindings: [{ user_id: 17, person_id: 31, email, verified: true }],
          });
        case '/api/v1/gifting/occurrences':
          return Response.json([]);
        case '/api/v1/gifting/chat/pair/approve':
          expect(url.search).toBe('');
          expect(options?.method).toBe('POST');
          expect(options?.body).toBe(JSON.stringify({ code }));
          return new Response(null, { status: 204 });
        default:
          throw new Error('Unexpected API route during pairing rehearsal');
      }
    });
    vi.stubGlobal('fetch', fetchApi);
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <EmbeddedRoutes entry={entry} />
        </AuthProvider>
      </QueryClientProvider>
    );

    await screen.findByRole('heading', { name: entry });
    const nav = screen.getByRole('navigation', { name: 'Main navigation' });
    fireEvent.click(within(nav).getByRole('button', { name: 'More' }));
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('link', { name: 'Connect a Mac' }));
    expect(await screen.findByText(email)).toBeVisible();
    fireEvent.change(await screen.findByRole('textbox', { name: 'Pairing code' }), { target: { value: code } });
    fireEvent.click(screen.getByRole('button', { name: 'Review pairing' }));
    expect(screen.getByText(code)).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Approve pairing' }));
    expect(await screen.findByText('Pairing approved.')).toBeVisible();
    fireEvent.click(screen.getByRole('link', { name: 'Open Confetti chat' }));
    expect(await screen.findByRole('heading', { name: 'Chat with Confetti' })).toBeVisible();
    expect(fetchApi.mock.calls.filter(([url]) => url.endsWith('/gifting/chat/pair/approve'))).toHaveLength(1);
    expect(navigation.push).not.toHaveBeenCalled();
  });
});
