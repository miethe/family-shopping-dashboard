import FamilyGiftingKit
import SwiftUI

struct GiftMoreDetailsDraft {
    private let originalLinks: [LabeledLink]
    var notes: String
    var quantity: String
    var salePrice: String
    var purchaseDate: CalendarDate?
    var links: [LabeledLink]
    var stores: [CatalogEntry]
    var description: String
    var priority: GiftPriority
    var purchaser: Int?
    var source: String

    init(gift: Gift?) {
        notes = gift?.notes ?? ""
        quantity = gift.map { String($0.quantity) } ?? "1"
        salePrice = gift?.salePrice.map(GiftSheetDraft.priceText) ?? ""
        purchaseDate = gift?.purchaseDate
        originalLinks = gift?.additionalUrls ?? []
        links = originalLinks
        stores = gift?.stores.map { CatalogEntry(id: $0.id, name: $0.name) } ?? []
        description = gift?.description ?? ""
        priority = gift?.priority ?? .medium
        purchaser = gift?.purchaserId
        source = gift?.source ?? ""
    }

    var isValid: Bool {
        (Int(quantity.trimmed) ?? 0) > 0 &&
            (salePrice.trimmed.isEmpty || GiftSheetDraft.amount(salePrice) != nil) &&
            (links == originalLinks || links.allSatisfy {
                (1...120).contains($0.label.trimmed.count) && GiftSheetDraft.normalizedLink($0.url) != nil
            })
    }

    func update(from gift: Gift, notesOnly: Bool) -> GiftUpdate {
        let original = Self(gift: gift)
        var update = GiftUpdate()
        if notes != original.notes {
            update.notes = notes.trimmed.nonempty
            if update.notes == nil { update.clearing.insert(.notes) }
        }
        guard !notesOnly else { return update }
        if quantity != original.quantity { update.quantity = Int(quantity.trimmed) }
        if salePrice != original.salePrice {
            update.salePrice = GiftSheetDraft.amount(salePrice)
            if update.salePrice == nil { update.clearing.insert(.salePrice) }
        }
        if purchaseDate != original.purchaseDate {
            update.purchaseDate = purchaseDate
            if update.purchaseDate == nil { update.clearing.insert(.purchaseDate) }
        }
        if links != original.links {
            update.additionalUrls = links.map {
                LabeledLink(label: $0.label.trimmed, url: GiftSheetDraft.normalizedLink($0.url) ?? $0.url)
            }
        }
        if stores.map(\.id) != original.stores.map(\.id) { update.storeIds = stores.map(\.id) }
        if description != original.description {
            update.description = description.trimmed.nonempty
            if update.description == nil { update.clearing.insert(.description) }
        }
        if priority != original.priority { update.priority = priority }
        if purchaser != original.purchaser {
            update.purchaserId = purchaser
            if update.purchaserId == nil { update.clearing.insert(.purchaserId) }
        }
        if source != original.source {
            update.source = source.trimmed.nonempty
            if update.source == nil { update.clearing.insert(.source) }
        }
        return update
    }
}

struct GiftMoreDetails: View {
    let model: AppModel
    @Binding var draft: GiftMoreDetailsDraft
    @Binding var busy: Bool
    let notesOnly: Bool

    var body: some View {
        GiftSheetField(title: "Notes") {
            TextField("Delivery or hiding-place notes", text: $draft.notes, axis: .vertical)
                .lineLimit(3...8).padding(.vertical, 8)
        }
        if !notesOnly {
            GiftSheetField(title: "Quantity") {
                TextField("Quantity", text: $draft.quantity).keyboardType(.numberPad)
            }
            GiftSheetField(title: "Sale price") {
                TextField("Sale price", text: $draft.salePrice).keyboardType(.decimalPad)
            }
            purchaseDate
            extraLinks
            DisclosureGroup("More stores") {
                GiftCatalogPicker(model: model, kind: .store, selected: draft.stores,
                                  onSelect: toggleStore, busy: $busy).padding(.top, 8)
            }
            .font(ConfettiFont.label)
            .frame(minHeight: 44)
            GiftSheetField(title: "Description") {
                TextField("Description", text: $draft.description, axis: .vertical).padding(.vertical, 8)
            }
            Picker("Priority", selection: $draft.priority) {
                Text("Low").tag(GiftPriority.low)
                Text("Medium").tag(GiftPriority.medium)
                Text("High").tag(GiftPriority.high)
            }
            .frame(minHeight: 44)
            Picker("Purchaser", selection: $draft.purchaser) {
                Text("Unassigned").tag(nil as Int?)
                if let purchaser = draft.purchaser, !model.people.contains(where: { $0.id == purchaser }) {
                    Text("Current purchaser").tag(Optional(purchaser))
                }
                ForEach(model.people) { Text($0.displayName).tag(Optional($0.id)) }
            }
            .frame(minHeight: 44)
            GiftSheetField(title: "Source") { TextField("Source", text: $draft.source) }
            if !draft.isValid {
                Text("Enter a positive quantity, a valid sale price if used, and a name and URL for each extra link.")
                    .font(ConfettiFont.detail)
            }
        }
    }

    private var purchaseDate: some View {
        VStack(alignment: .leading, spacing: 4) {
            Toggle("Purchase date", isOn: Binding(
                get: { draft.purchaseDate != nil },
                set: { draft.purchaseDate = $0 ? Self.calendarDay(Date()) : nil }
            )).frame(minHeight: 44)
            if draft.purchaseDate != nil {
                DatePicker("Purchased on", selection: Binding(
                    get: { draft.purchaseDate?.date ?? Date() },
                    set: { draft.purchaseDate = Self.calendarDay($0) }
                ), displayedComponents: .date)
                .environment(\.calendar, Calendar(identifier: .gregorian))
                .frame(minHeight: 44)
            }
        }
        .font(ConfettiFont.label)
    }

    private var extraLinks: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Extra links").font(ConfettiFont.label)
            ForEach(draft.links.indices, id: \.self) { index in
                GiftSheetField(title: "Link name") {
                    TextField("Link name", text: Binding(
                        get: { draft.links[index].label },
                        set: { draft.links[index] = LabeledLink(label: $0, url: draft.links[index].url) }
                    ))
                }
                GiftSheetField(title: "URL") {
                    TextField("https://", text: Binding(
                        get: { draft.links[index].url },
                        set: { draft.links[index] = LabeledLink(label: draft.links[index].label, url: $0) }
                    )).keyboardType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled()
                }
                Button("Remove link", systemImage: "minus.circle") { draft.links.remove(at: index) }
                    .buttonStyle(ConfettiButtonStyle(.tertiary))
            }
            Button("Add link", systemImage: "plus") { draft.links.append(LabeledLink(label: "", url: "")) }
                .buttonStyle(ConfettiButtonStyle(.secondary))
        }
    }

    private func toggleStore(_ entry: CatalogEntry) {
        if draft.stores.contains(where: { $0.id == entry.id }) { draft.stores.removeAll { $0.id == entry.id } }
        else { draft.stores.append(entry) }
    }

    private static func calendarDay(_ date: Date) -> CalendarDate? {
        let parts = Calendar(identifier: .gregorian).dateComponents([.year, .month, .day], from: date)
        guard let year = parts.year, let month = parts.month, let day = parts.day else { return nil }
        return CalendarDate(String(format: "%04d-%02d-%02d", year, month, day))
    }
}
