'use client';

import { useState, FormEvent } from 'react';
import Link from 'next/link';
import { useAuth } from '@/hooks/useAuth';
import { Hero, styles } from '@/components/gifting/shared';
import { Button } from '@/components/ui/button';

export default function LoginPage() {
  const { login, loading, error } = useAuth();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [validationError, setValidationError] = useState<string | null>(null);

  const handleSubmit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setValidationError(null);

    // Client-side validation
    if (!email.trim()) {
      setValidationError('Email is required');
      return;
    }

    if (!password) {
      setValidationError('Password is required');
      return;
    }

    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
      setValidationError('Please enter a valid email address');
      return;
    }

    try {
      await login(email.trim(), password);
      // AuthContext handles redirect to /dashboard on success
    } catch (err) {
      // Error is already set in AuthContext
      console.error('Login error:', err);
    }
  };

  const displayError = validationError || error;

  const fieldClass =
    'w-full px-4 py-3 bg-white border border-[rgb(var(--line))] rounded-[10px] text-base text-[rgb(var(--ink))] placeholder:text-[rgb(var(--muted))] focus:outline-none focus:border-primary-600 focus:ring-2 focus:ring-primary-100 min-h-[44px]';
  const labelClass = 'block mb-2 text-xs font-semibold text-[rgb(var(--ink))] uppercase tracking-wide';

  return (
    <div className="min-h-[100dvh] bg-bg-base p-4 flex items-center justify-center">
      <div className="w-full max-w-md space-y-5">
        {/* Hero, same banner as the Events screens */}
        <Hero eyebrow="Gather & give" title="Family Gifting" className={styles.authHero}>
          <p>Sign in to keep your gift plans together.</p>
        </Hero>

        <div className="bg-surface-primary border border-[rgb(var(--line))] rounded-large p-6">
          <h2 className="font-display text-2xl font-bold mb-5 text-[rgb(var(--ink))]">Log in</h2>

          <form onSubmit={handleSubmit} className="space-y-5">
            {displayError && (
              <div className="p-3 rounded-[10px] bg-[#f9e9e5] border border-[#d9a99d] text-[#7a2b1d] text-sm" role="alert">
                {displayError}
              </div>
            )}

            <div>
              <label className={labelClass} htmlFor="email">Email</label>
              <input
                className={fieldClass}
                id="email"
                name="email"
                placeholder="you@example.com"
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                disabled={loading}
                required
                autoComplete="email"
                autoFocus
              />
            </div>

            <div>
              <label className={labelClass} htmlFor="password">Password</label>
              <input
                className={fieldClass}
                id="password"
                name="password"
                placeholder="Enter your password"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                disabled={loading}
                required
                autoComplete="current-password"
              />
            </div>

            <Button
              type="submit"
              disabled={loading}
              className="w-full rounded-full min-h-[48px]"
              aria-busy={loading}
            >
              {loading ? 'Signing in...' : 'Log In'}
            </Button>
          </form>
        </div>

        <p className="text-center text-[rgb(var(--muted))]">
          Don&apos;t have an account?{' '}
          <Link href="/register" className="font-semibold text-primary-600 underline underline-offset-4 min-h-[44px] inline-flex items-center ml-1">
            Sign Up
          </Link>
        </p>
      </div>
    </div>
  );
}
