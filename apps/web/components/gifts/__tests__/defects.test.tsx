import { render, screen, fireEvent, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { GiftCard } from '../GiftCard';
import { GiftNotesField } from '../GiftNotesField';
import { EntityModal } from '@/components/modals/EntityModal';
import { GroupMultiSelect } from '@/components/common/GroupMultiSelect';
import { formatDateCustom } from '@/lib/date-utils';
import { dateLabel } from '@/components/gifting/shared';

const attach = vi.fn();
vi.mock('@/hooks/useGifts', () => ({ useUpdateGift: () => ({ mutate: vi.fn() }), useAttachPeopleToGift: () => ({ mutate: attach }) }));
vi.mock('@/hooks/usePersons', () => ({ usePersons: () => ({ data: { items: [{ id: 7, display_name: 'Example Person' }] }, isLoading: false }) }));
vi.mock('@/hooks/useGroups', () => ({ useGroups: () => ({ data: { items: [] } }), useCreateGroup: () => ({ mutateAsync: vi.fn(), isPending: false }) }));
vi.mock('@/components/modals/PersonQuickCreateModal', () => ({ PersonQuickCreateModal: () => null }));
vi.mock('@/components/gifts/StatusButton', () => ({ StatusButton: () => null }));
vi.mock('@/components/gifts/GiftQuickPurchaseButton', () => ({ GiftQuickPurchaseButton: () => null }));
vi.mock('@/components/gifts/ListPickerDropdown', () => ({ ListPickerDropdown: () => null }));
vi.mock('@/components/gifts/PriceEditDialog', () => ({ PriceEditDialog: () => null }));
vi.mock('@/components/ui/use-toast', () => ({ useToast: () => ({ toast: vi.fn() }) }));

describe('walkthrough defects', () => {
  it('opens the phone recipient picker and attaches the selected person', () => {
    render(<GiftCard gift={{ id: 1, name: 'Example gift', status: 'idea', person_ids: [] } as never} />);
    fireEvent.click(screen.getByRole('button', { name: 'More actions' }));
    fireEvent.click(screen.getByText('Assign Recipient'));
    const dialog = screen.getByRole('dialog', { name: 'Assign recipient' });
    fireEvent.click(within(dialog).getByRole('button', { name: /Select recipient/ }));
    fireEvent.change(within(dialog).getByLabelText('Search persons'), { target: { value: 'Example' } });
    fireEvent.click(within(dialog).getByRole('option', { name: /Example Person/ }));
    expect(attach).toHaveBeenCalledWith([7]);
  });
  it('keeps Christmas on December 25 in a negative offset timezone', () => {
    const previous = process.env.TZ; process.env.TZ = 'America/New_York';
    try {
      expect(new Date('2026-12-25').getDate()).toBe(24);
      expect(formatDateCustom('2026-12-25', { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' })).toBe('Fri, Dec 25, 2026');
      expect(dateLabel('2026-12-25')).toBe('Dec 25, 2026');
    } finally { process.env.TZ = previous; }
  });
  it('constrains the person dialog and wraps group creation controls', () => {
    render(<EntityModal open onOpenChange={vi.fn()} entityType="person" title="Example"><GroupMultiSelect value={[]} onChange={vi.fn()} /></EntityModal>);
    const dialog = screen.getByRole('dialog');
    expect(dialog.className).toContain('w-[calc(100%-2rem)]');
    fireEvent.click(screen.getByText('Add New Group'));
    expect(screen.getByPlaceholderText('Group name').parentElement?.parentElement?.className).toContain('flex-wrap');
  });
  it('explains the same household and recipient visibility for gift notes', () => {
    render(<GiftNotesField value="" onChange={vi.fn()} />);
    expect(screen.getByLabelText('Where it is / notes')).toHaveAttribute('placeholder', 'Add notes about this gift...');
    expect(screen.getByText('Shared with your household and hidden from the recipient until the gift is received.')).toBeInTheDocument();
  });
});
