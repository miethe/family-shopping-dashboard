import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { GiftImage } from '../GiftImage';

const photo = 'http://localhost:3000/sample-puzzle.png';
const markUrl = '/catalog-marks/' + 'a'.repeat(64) + '.png';
const brand = { name: 'Sample Workshop', mark_url: markUrl };

describe('GiftImage', () => {
  it.each(['idea', 'wrapped', 'purchased'] as const)('prefers the photo for %s', (status) => {
    const { container } = render(<GiftImage src={photo} alt="Puzzle" status={status} brand={brand} />);
    expect(container.firstChild).toHaveAttribute('data-look', 'photo');
    expect(screen.getByRole('img', { name: 'Puzzle' })).toHaveAttribute('src', photo);
    expect(screen.queryByRole('img', { name: brand.name })).not.toBeInTheDocument();
  });

  it.each(['idea', 'wrapped'] as const)('preserves the %s artwork when there is a brand', (status) => {
    const { container } = render(<GiftImage alt="Puzzle" status={status} brand={brand} />);
    expect(container.firstChild).toHaveAttribute('data-look', status);
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
    expect(screen.queryByText(brand.name)).not.toBeInTheDocument();
  });

  it.each(['selected', 'purchased', 'to_buy', 'bought'] as const)('shows a brand mark for %s', (status) => {
    const { container } = render(<GiftImage alt="Puzzle" status={status} brand={brand} />);
    expect(container.firstChild).toHaveAttribute('data-look', 'brand');
    expect(screen.getByRole('img', { name: brand.name }).getAttribute('src')).toMatch(
      new RegExp(`${markUrl}$`),
    );
  });

  it('shows the brand name when the instance omits the mark', () => {
    render(<GiftImage alt="Puzzle" status="purchased" brand={{ ...brand, mark_url: null }} />);
    expect(screen.getByText(brand.name)).toBeVisible();
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
  });

  it('falls back to the brand name if the mark cannot load', () => {
    render(<GiftImage alt="Puzzle" status="purchased" brand={brand} />);
    fireEvent.error(screen.getByRole('img', { name: brand.name }));
    expect(screen.getByText(brand.name)).toBeVisible();
  });

  it('shows the plain gift drawing when there is no brand', () => {
    const { container } = render(<GiftImage alt="Puzzle" status="purchased" />);
    expect(container.firstChild).toHaveAttribute('data-look', 'plain');
    expect(container.querySelector('svg')).toBeInTheDocument();
  });

  it('replaces a stand-in in the same frame when a picture is added', () => {
    const { container, rerender } = render(<GiftImage alt="Puzzle" status="purchased" brand={brand} />);
    const frame = container.firstChild;
    expect(frame).toHaveAttribute('data-look', 'brand');
    rerender(<GiftImage alt="Puzzle" status="purchased" brand={brand} src={photo} />);
    expect(container.firstChild).toBe(frame);
    expect(frame).toHaveAttribute('data-look', 'photo');
    expect(screen.getByRole('img', { name: 'Puzzle' })).toHaveAttribute('src', photo);
    expect(screen.queryByRole('img', { name: brand.name })).not.toBeInTheDocument();
  });
});
