import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { GiftPriority, type ListItemWithGift } from '@/types';
import { KanbanView } from '../KanbanView';

const { mutate } = vi.hoisted(() => ({ mutate: vi.fn() }));
vi.mock('@/hooks/useListItems', () => ({
  useUpdateListItemStatus: () => ({ mutate, isPending: false }),
}));

const item: ListItemWithGift = {
  id: 12, list_id: 5, gift_id: 27, status: 'idea', quantity: 1, created_at: '', updated_at: '',
  gift: {
    id: 27, name: 'Lantern kit', url: null, price: null, image_url: null,
    priority: GiftPriority.MEDIUM, quantity: 1, sale_price: null,
  },
};

function touch(type: string, target: Element, x: number, y: number) {
  fireEvent(target, Object.assign(new Event(type, { bubbles: true }), {
    pointerType: 'touch', pointerId: 1, isPrimary: true, clientX: x, clientY: y,
  }));
}

afterEach(() => {
  mutate.mockReset();
  vi.restoreAllMocks();
});

describe('Kanban status moves on touch screens', () => {
  it('moves a card with its labeled select without opening the card', async () => {
    const open = vi.fn();
    const user = userEvent.setup();
    render(<KanbanView listId={5} items={[item]} onItemClick={open} />);

    await user.selectOptions(screen.getByRole('combobox', { name: 'Move Lantern kit to another status' }), 'received');

    expect(mutate).toHaveBeenCalledWith({ itemId: 12, status: 'received' }, expect.any(Object));
    expect(open).not.toHaveBeenCalled();
  });

  it('exposes all four drop targets during a touch drag and moves to the hit target', () => {
    const { container } = render(<KanbanView listId={5} items={[item]} />);
    const handle = container.querySelector<HTMLElement>('[data-kanban-handle="12"]')!;
    handle.setPointerCapture = vi.fn();
    const descriptor = Object.getOwnPropertyDescriptor(document, 'elementFromPoint');
    Object.defineProperty(document, 'elementFromPoint', {
      configurable: true,
      value: () => container.querySelector('[data-kanban-destination="selected"]'),
    });

    try {
      touch('pointerdown', handle, 80, 150);
      touch('pointermove', handle, 82, 154);
      expect(container.querySelector('[data-kanban-destination]')).toBeNull();
      touch('pointermove', handle, 150, 650);
      expect(container.querySelectorAll('[data-kanban-destination]')).toHaveLength(4);
      touch('pointerup', handle, 150, 650);

      expect(handle.setPointerCapture).toHaveBeenCalledWith(1);
      expect(mutate).toHaveBeenCalledWith({ itemId: 12, status: 'selected' }, expect.any(Object));
      expect(container.querySelector('[data-kanban-destination]')).toBeNull();
    } finally {
      if (descriptor) Object.defineProperty(document, 'elementFromPoint', descriptor);
      else Reflect.deleteProperty(document, 'elementFromPoint');
    }
  });

  it('clears the drag after the system cancels the touch', () => {
    const { container } = render(<KanbanView listId={5} items={[item]} />);
    const handle = container.querySelector<HTMLElement>('[data-kanban-handle="12"]')!;
    handle.setPointerCapture = vi.fn();
    const hitTest = vi.fn().mockReturnValue(null);
    const descriptor = Object.getOwnPropertyDescriptor(document, 'elementFromPoint');
    Object.defineProperty(document, 'elementFromPoint', { configurable: true, value: hitTest });

    try {
      touch('pointerdown', handle, 80, 150);
      touch('pointermove', handle, 150, 650);
      touch('pointercancel', handle, 150, 650);

      expect(hitTest).toHaveBeenCalled();
      expect(mutate).not.toHaveBeenCalled();
      expect(container.querySelector('[data-kanban-destination]')).toBeNull();
    } finally {
      if (descriptor) Object.defineProperty(document, 'elementFromPoint', descriptor);
      else Reflect.deleteProperty(document, 'elementFromPoint');
    }
  });
});
