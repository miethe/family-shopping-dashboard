/**
 * KanbanView Component
 *
 * Kanban board layout displaying items in four columns:
 * - Idea (yellow)
 * - To Buy (red)
 * - Purchased (green/teal)
 * - Gifted (purple)
 *
 * Responsive: horizontal scroll on mobile, grid on desktop.
 * Includes drag-and-drop functionality with optimistic updates.
 */

'use client';

import { useState, useCallback, useEffect, useRef, type PointerEvent } from 'react';
import { KanbanColumn } from './KanbanColumn';
import { kanbanStatusLabels } from './KanbanCard';
import { useUpdateListItemStatus } from '@/hooks/useListItems';
import type { ListItemWithGift, ListItemStatus } from '@/types';

interface KanbanViewProps {
  items: ListItemWithGift[];
  listId: number;
  onAddItem?: (status: ListItemStatus) => void;
  onItemClick?: (item: ListItemWithGift) => void;
}

// Define the four columns for the Kanban board
const kanbanColumns: ListItemStatus[] = ['idea', 'selected', 'purchased', 'received'];

function touchDestination(x: number, y: number) {
  const value = document.elementFromPoint(x, y)?.closest<HTMLElement>('[data-kanban-destination]')
    ?.dataset.kanbanDestination;
  return kanbanColumns.find((status) => status === value);
}

/**
 * Group items by status for Kanban display
 */
function groupItemsForKanban(items: ListItemWithGift[]): Record<ListItemStatus, ListItemWithGift[]> {
  const grouped: Record<ListItemStatus, ListItemWithGift[]> = {
    idea: [],
    selected: [],
    purchased: [],
    received: [],
  };

  items.forEach((item) => {
    if (grouped[item.status]) {
      grouped[item.status].push(item);
    }
  });

  return grouped;
}

export function KanbanView({ items, listId, onAddItem, onItemClick }: KanbanViewProps) {
  // Local state for optimistic updates
  const [optimisticItems, setOptimisticItems] = useState<ListItemWithGift[]>(items);
  const [draggedItem, setDraggedItem] = useState<ListItemWithGift | null>(null);
  const touchSource = useRef<{ pointer: number; item: ListItemWithGift; x: number; y: number; moved: boolean } | null>(null);
  const [touchDrag, setTouchDrag] = useState<{ x: number; y: number; target?: ListItemStatus }>();

  // Update local state when items prop changes (from server)
  useEffect(() => {
    setOptimisticItems(items);
  }, [items]);

  // Mutation hook for updating item status
  const updateStatusMutation = useUpdateListItemStatus(listId);

  // Group items by status
  const groupedItems = groupItemsForKanban(optimisticItems);

  /**
   * Handle drag start - store the dragged item
   */
  const handleDragStart = useCallback((item: ListItemWithGift) => {
    setDraggedItem(item);
  }, []);

  /**
   * Handle drag end - clear the dragged item
   */
  const handleDragEnd = useCallback(() => {
    setDraggedItem(null);
  }, []);

  /**
   * Handle drop - update item status with optimistic update
   */
  const move = useCallback(
    (item: ListItemWithGift, targetStatus: ListItemStatus) => {
      if (item.status === targetStatus) return;
      const previousStatus = item.status;
      const itemId = item.id;

      // Optimistic update: Update UI immediately
      setOptimisticItems((prevItems) =>
        prevItems.map((item) =>
          item.id === itemId ? { ...item, status: targetStatus } : item
        )
      );

      // API call to persist the change
      updateStatusMutation.mutate(
        { itemId, status: targetStatus },
        {
          onError: (error) => {
            // Rollback on error: revert to previous status
            console.error('Failed to update item status:', error);
            setOptimisticItems((prevItems) =>
              prevItems.map((item) =>
                item.id === itemId ? { ...item, status: previousStatus } : item
              )
            );
          },
        }
      );

    },
    [updateStatusMutation]
  );

  function handleDrop(status: ListItemStatus) {
    if (draggedItem) move(draggedItem, status);
    setDraggedItem(null);
  }

  function startTouch(event: PointerEvent<HTMLDivElement>) {
    if (event.pointerType !== 'touch' || !event.isPrimary) return;
    const handle = (event.target as Element).closest<HTMLElement>('[data-kanban-handle]');
    const item = optimisticItems.find(({ id }) => String(id) === handle?.dataset.kanbanHandle);
    if (!handle || !item || updateStatusMutation.isPending) return;
    event.preventDefault();
    handle.setPointerCapture(event.pointerId);
    touchSource.current = { pointer: event.pointerId, item, x: event.clientX, y: event.clientY, moved: false };
  }

  function updateTouch(event: PointerEvent<HTMLDivElement>) {
    const source = touchSource.current;
    if (!source || source.pointer !== event.pointerId) return;
    const { clientX: x, clientY: y } = event;
    if (!source.moved && Math.hypot(x - source.x, y - source.y) < 8) return;
    source.moved = true;
    setTouchDrag({ x, y, target: touchDestination(x, y) });
  }

  function endTouch(event: PointerEvent<HTMLDivElement>) {
    const source = touchSource.current;
    if (!source || source.pointer !== event.pointerId) return;
    touchSource.current = null;
    const destination = event.type === 'pointerup' && source.moved && touchDestination(event.clientX, event.clientY);
    if (destination) move(source.item, destination);
    setTouchDrag(undefined);
  }

  return (
    <div
      className="flex h-full gap-6 overflow-x-auto pb-4 snap-x md:grid md:grid-cols-4 md:overflow-visible"
      onPointerDown={startTouch}
      onPointerMove={updateTouch}
      onPointerUp={endTouch}
      onPointerCancel={endTouch}
      onLostPointerCapture={endTouch}
    >
      {kanbanColumns.map((status) => (
        <KanbanColumn
          key={status}
          status={status}
          items={groupedItems[status]}
          onAddItem={onAddItem}
          onDragStart={handleDragStart}
          onDragEnd={handleDragEnd}
          onDrop={handleDrop}
          onMove={move}
          moving={updateStatusMutation.isPending}
          isDragOver={draggedItem !== null && draggedItem.status !== status}
          onItemClick={onItemClick}
        />
      ))}
      {touchDrag && (
        <>
          <div
            aria-hidden="true"
            className="pointer-events-none fixed z-[60] max-w-48 rounded-lg bg-slate-900 px-3 py-2 text-sm text-white shadow-lg"
            style={{
              left: `clamp(6.5rem, ${touchDrag.x}px, calc(100vw - 6.5rem))`,
              top: touchDrag.y,
              transform: `translate(-50%, calc(-100% - ${touchDrag.target ? 72 : 16}px))`,
            }}
          >
            {touchSource.current?.item.gift?.name}
          </div>
          <div
            aria-hidden="true"
            className="fixed inset-x-2 bottom-[calc(env(safe-area-inset-bottom)+4.5rem)] z-[60] grid grid-cols-4 gap-1 rounded-xl border border-slate-200 bg-white p-2 shadow-lg dark:border-slate-700 dark:bg-slate-900"
          >
            {kanbanColumns.map((status) => (
              <div
                key={status}
                data-kanban-destination={status}
                className={`grid min-h-12 place-items-center rounded-lg px-1 text-center text-xs ${touchDrag.target === status
                  ? 'bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900'
                  : 'bg-slate-100 text-slate-900 dark:bg-slate-700 dark:text-slate-100'}`}
              >
                {kanbanStatusLabels[status]}
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  );
}
