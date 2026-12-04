// Safari invokes this object in the page before handing the item to ShareIdea.
var ExtensionPreprocessingJS = {
    run: function (request) {
        const text = (value, max) =>
            typeof value === "string" ? value.trim().slice(0, max) : "";
        const webURL = (value) => {
            if (typeof value !== "string" || !value.trim()) return "";
            try {
                const url = new URL(value, document.baseURI);
                return ["https:", "http:"].includes(url.protocol) && !url.username &&
                    !url.password && url.href.length <= 2048 ? url.href : "";
            } catch {
                return "";
            }
        };
        const values = (value) => Array.isArray(value) ? value : [value];
        const findProduct = (value, depth = 0) => {
            if (!value || typeof value !== "object" || depth > 8) return undefined;
            if (Array.isArray(value)) {
                for (const node of value) {
                    const found = findProduct(node, depth + 1);
                    if (found) return found;
                }
            } else {
                if (values(value["@type"]).some(type =>
                    type === "Product" || /^https?:\/\/schema\.org\/Product$/.test(type))) return value;
                return findProduct(value["@graph"], depth + 1) || findProduct(value.mainEntity, depth + 1);
            }
        };
        const meta = (property) =>
            document.querySelector('meta[property="' + property + '"]')?.content || "";
        const amount = (value) => {
            const raw = typeof value === "number" ? String(value) : text(value, 32);
            return /^\d+(\.\d+)?$/.test(raw) ? raw : "";
        };

        let product;
        for (const node of Array.from(document.querySelectorAll('script[type="application/ld+json"]')).slice(0, 32)) {
            if (node.textContent.length > 262144) continue;
            try {
                product = findProduct(JSON.parse(node.textContent));
                if (product) break;
            } catch {
                // An invalid block doesn't prevent reading subsequent blocks or Open Graph.
            }
        }
        const offers = values(product?.offers).filter(offer => offer && typeof offer === "object");
        const offer = offers.find(entry => amount(entry.price ?? entry.lowPrice ?? entry.priceSpecification?.price));
        const structuredPrice = amount(offer?.price ?? offer?.lowPrice ?? offer?.priceSpecification?.price);
        const title = text(product?.name, 255) || text(meta("og:title"), 255) || text(document.title, 255);
        const image = values(product?.image)
            .map(item => webURL(typeof item === "string" ? item : item?.url || item?.contentUrl))
            .find(Boolean) || webURL(meta("og:image"));
        const price = structuredPrice || amount(meta("product:price:amount"));
        const currency = structuredPrice ? (offer.priceCurrency || offer.priceSpecification?.priceCurrency) : meta("product:price:currency");
        const result = {};
        const url = webURL(document.location.href);
        if (url) result.url = url;
        if (title) result.title = title;
        if (image) result.image = image;
        if (price) result.price = price;
        if (typeof currency === "string" && /^[A-Za-z]{3}$/.test(currency)) result.currency = currency.toUpperCase();
        request.completionFunction(result);
    }
};
