# Common Components

## GiftImage

Supply the gift's image URL, status and brand. The component shows the photo when available, then the artwork for ideas or wrapped gifts, then the brand mark or name for gifts to buy or already bought. Gifts without a stand-in use the gift drawing. Catalog marks come from the configured instance when enabled.

Size the parent to set the picture's frame and aspect ratio. Use an empty alt when the gift name already labels the surrounding control.

```tsx
<div className="aspect-square rounded-xl">
  <GiftImage
    src={gift.image_url}
    alt={gift.name}
    status={gift.status}
    brand={gift.brand}
    sizes="(max-width: 640px) 50vw, 25vw"
  />
</div>
```
