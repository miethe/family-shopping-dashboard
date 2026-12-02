'use client';

import { useState, FormEvent } from 'react';
import Link from 'next/link';
import { useAuth } from '@/hooks/useAuth';
import { Hero, styles } from '@/components/gifting/shared';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';

export default function RegisterPage() {
  const { register, loading, error } = useAuth();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [validationError, setValidationError] = useState<string | null>(null);

  const handleSubmit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setValidationError(null);

    // Client-side validation
    if (!email.trim()) {
      setValidationError('Email is required');
      return;
    }

    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
      setValidationError('Please enter a valid email address');
      return;
    }

    if (!password) {
      setValidationError('Password is required');
      return;
    }

    if (password.length < 8) {
      setValidationError('Password must be at least 8 characters long');
      return;
    }

    if (!confirmPassword) {
      setValidationError('Please confirm your password');
      return;
    }

    if (password !== confirmPassword) {
      setValidationError('Passwords do not match');
      return;
    }

    try {
      await register(email.trim(), password);
      // AuthContext handles redirect to /dashboard on success
    } catch (err) {
      // Error is already set in AuthContext
      console.error('Registration error:', err);
    }
  };

  const displayError = validationError || error;

  return (
    <div className="min-h-[100dvh] bg-bg-base p-4 flex items-center justify-center">
      <div className="w-full max-w-md space-y-5">
        <Hero eyebrow="Gather & give" title="Create Account" className={styles.authHero}>
          <p>Sign up to start planning gifts together.</p>
        </Hero>

        <form onSubmit={handleSubmit} className="space-y-4 bg-surface-primary border border-[rgb(var(--line))] rounded-large p-6">
          {displayError && (
            <div
              className="p-3 rounded-[10px] bg-[#f9e9e5] border border-[#d9a99d] text-[#7a2b1d] text-sm"
              role="alert"
              aria-live="assertive"
            >
              {displayError}
            </div>
          )}

          <Input
            type="email"
            label="Email"
            placeholder="you@example.com"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            disabled={loading}
            required
            autoComplete="email"
            autoFocus
          />

          <Input
            type="password"
            label="Password"
            placeholder="At least 8 characters"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            disabled={loading}
            required
            autoComplete="new-password"
          />

          <Input
            type="password"
            label="Confirm Password"
            placeholder="Re-enter your password"
            value={confirmPassword}
            onChange={(e) => setConfirmPassword(e.target.value)}
            disabled={loading}
            required
            autoComplete="new-password"
          />

          <Button
            type="submit"
            className="w-full rounded-full"
            isLoading={loading}
            disabled={loading}
          >
            {loading ? 'Creating account...' : 'Create Account'}
          </Button>
        </form>

        <p className="text-center text-sm text-[rgb(var(--muted))]">
          Already have an account?{' '}
          <Link href="/login" className="text-primary-600 font-semibold underline underline-offset-4 min-h-[44px] inline-flex items-center ml-1">
            Sign in
          </Link>
        </p>
      </div>
    </div>
  );
}
