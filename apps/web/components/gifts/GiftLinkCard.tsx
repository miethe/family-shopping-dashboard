'use client';

import { CatalogMark } from '@/components/common/CatalogMark';
import { pulledPrice, type GiftLinkPreview } from '@/lib/api/gift-preview';
import { GiftImage } from '@/components/common/GiftImage';
import styles from './gift-sheet.module.css';

export function GiftLinkCard({ preview, onAccept, onFix }: {
  preview: GiftLinkPreview;
  onAccept: () => void;
  onFix: () => void;
}) {
  const { title, image_url, price, currency, price_unsure, store, url } = preview;
  const domain = store?.domain || new URL(url).hostname.replace(/^www\./, '');
  return (
    <section className={styles.linkCard} aria-label="Link preview">
      {image_url && <GiftImage src={image_url} alt={title ?? 'Product picture'}
        className={styles.linkPhoto} imageClassName={styles.linkPhotoImage} sizes="350px" />}
      {title && <strong className={styles.linkTitle}>{title}</strong>}
      <div className={styles.linkDetails}>
        {store && <CatalogMark url={store.mark_url} alt={store.name} className={styles.linkMark}
          fallback={<span className={styles.linkMark} aria-hidden="true">{store.name.charAt(0)}</span>} />}
        <span className={styles.linkShop}>from {domain}</span>
        {price !== null && <strong>{pulledPrice(price, currency, price_unsure)}</strong>}
      </div>
      <div className={styles.linkActions}>
        <button type="button" className={styles.primary} onClick={onAccept}>Looks right</button>
        <button type="button" className={styles.soft} onClick={onFix}>Fix something</button>
      </div>
    </section>
  );
}
