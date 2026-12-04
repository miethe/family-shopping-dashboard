/**
 * ListItemRow Component
 *
 * Single list item row displaying gift name, price, status, and notes.
 * Shows gift image if available, opens gift detail modal on click.
 * Mobile-first with 44px touch targets.
 */

'use client';

import { GiftImage } from '@/components/common/GiftImage';
import { Badge } from '@/components/ui/badge';
import { GiftIcon } from '@/components/layout/icons';
import { GiftTitleLink } from '@/components/common/GiftTitleLink';
import { formatPrice } from '@/lib/utils';
import { GiftDetailModal, useEntityModal } from '@/components/modals';
import type { ListItemWithGift, ListItemStatus } from '@/types';

interface ListItemRowProps {
  item: ListItemWithGift;
  onStatusChange?: (newStatus: ListItemStatus) => void;
}

// Status badge variants
const statusVariants: Record<ListItemStatus, 'warning' | 'default' | 'success' | 'error'> = {
  idea: 'warning',
  selected: 'default',
  purchased: 'success',
  received: 'success',
};

export function ListItemRow({ item, onStatusChange }: ListItemRowProps) {
  const { open, entityId, openModal, closeModal } = useEntityModal('gift');

  return (
    <>
      <li className="p-4 flex items-center gap-4 min-h-[88px] hover:bg-gray-50 transition-colors">
        {/* Gift Image or Placeholder */}
        <GiftImage src={item.gift?.image_url} alt={item.gift?.name ?? "Gift"}
          brand={item.gift?.brand} status={item.gift?.status ?? item.status}
          sizes="48px" className="!w-12 !h-12 shrink-0 rounded" />

        {/* Gift Info */}
        <div className="flex-1 min-w-0">
          <div className="font-medium text-gray-900 block truncate">
            <GiftTitleLink
              name={item.gift?.name ?? `Gift #${item.gift_id}`}
              url={item.gift?.url}
            />
          </div>

          {/* Price */}
          {item.gift?.price && (
            <p className="text-sm text-gray-500 mt-0.5">
              ${formatPrice(item.gift.price)}
            </p>
          )}

          {/* Notes */}
          {item.notes && (
            <p className="text-sm text-gray-400 truncate mt-1">
              {item.notes}
            </p>
          )}
        </div>

        {/* Status Badge */}
        <div className="flex-shrink-0">
          <Badge variant={statusVariants[item.status]}>
            {item.status}
          </Badge>
        </div>
      </li>

      {/* Gift Detail Modal */}
      <GiftDetailModal
        giftId={entityId}
        open={open}
        onOpenChange={(isOpen) => {
          if (!isOpen) closeModal();
        }}
      />
    </>
  );
}
