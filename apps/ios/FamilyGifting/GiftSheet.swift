import FamilyGiftingKit
import GiftingExtensions
import SwiftUI

struct GiftSheet: View {
    let model: AppModel
    let onSaved: (Gift) -> Void
    let onHidden: () -> Void
    let notesOnly: Bool
    @State private var sharedLink: SharedGiftLink?
    @Environment(\.dismiss) private var dismiss
    @Environment(\.confettiTheme) private var theme
    @Environment(\.dynamicTypeSize) private var dynamicType

    @State private var gift: Gift?
    @State private var draft: GiftSheetDraft
    @State private var details: GiftMoreDetailsDraft
    @State private var page: EditPage?
    @State private var saved: Gift?
    @State private var savedShelf: [Gift] = []
    @State private var eligiblePeople: [Person]?
    @State private var holidays: [EventPlan] = []
    @State private var brands: [CatalogEntry] = []
    @State private var busy = false
    @State private var childBusy = false
    @State private var error: String?
    @State private var reviewedURL: String?
    @State private var preview: GiftLinkPreview?
    @State private var linkReview: GiftLinkReview?
    @State private var suggestedPrice: String?
    @State private var lookupAvailability: GiftLookupAvailability?
    @State private var lookupOpen = false
    @FocusState private var linkFocus: LinkField?

    private enum LinkField: Hashable { case name, url }

    private enum EditPage: Equatable { case step(GiftStep), details }
    private var step: GiftStep? {
        if gift == nil { return draft.step }
        if case let .step(step) = page { return step }
        return nil
    }

    init(model: AppModel, gift: Gift? = nil, notesOnly: Bool = false, sharedLink: SharedGiftLink? = nil,
         presetPersonID: Int? = nil, presetOccurrenceID: Int? = nil,
         onSaved: @escaping (Gift) -> Void = { _ in }, onHidden: @escaping () -> Void = {}) {
        self.model = model
        self.onSaved = onSaved
        self.onHidden = onHidden
        self.notesOnly = notesOnly
        _sharedLink = State(initialValue: sharedLink)
        _gift = State(initialValue: gift)
        var draft = GiftSheetDraft(gift: gift)
        if let sharedLink { draft.url = sharedLink.url }
        if gift == nil, let presetPersonID {
            draft.personIds = [presetPersonID]
            draft.occurrenceId = presetOccurrenceID
        }
        _draft = State(initialValue: draft)
        _details = State(initialValue: GiftMoreDetailsDraft(gift: gift))
        _page = State(initialValue: notesOnly ? .details : nil)
    }

    private var title: String {
        if saved != nil { return "Saved" }
        return step?.question ?? (notesOnly ? "Location notes" : page == .details ? "More details" : "Edit")
    }

    var body: some View {
        VStack(spacing: 0) {
            header
            ScrollViewReader { proxy in
                ScrollView {
                    VStack(alignment: .leading, spacing: 18) {
                        Text(title)
                            .font(ConfettiFont.display)
                            .accessibilityAddTraits(.isHeader)
                        if let saved {
                            savedCard(saved)
                                .task(id: saved.id) { await loadSavedShelf(for: saved) }
                            lookupButton("Find pictures and prices for this")
                        } else if let step {
                            fields(step)
                        } else if page == .details {
                            GiftMoreDetails(model: model, draft: $details, busy: $childBusy, notesOnly: notesOnly)
                        } else {
                            editRows
                            lookupButton("Find pictures and prices")
                        }
                        if let error { ErrorNotice(message: error) }
                    }
                    .padding(.horizontal, 20)
                    .padding(.vertical, 12)
                    .frame(maxWidth: 560)
                    .frame(maxWidth: .infinity)
                    .disabled(busy)
                }
                .id(title)
                .scrollDismissesKeyboard(.interactively)
                .defaultScrollAnchor(.top)
                .onChange(of: linkReview) { _, review in
                    if review == .offered && step == .recipient {
                        withAnimation { proxy.scrollTo("link-review", anchor: .bottom) }
                    }
                }
            }
            if saved != nil || gift == nil || page != nil {
                Divider()
                footer
            }
        }
        .foregroundStyle(ConfettiColor.ink)
        .background(theme.paper.ignoresSafeArea())
        .interactiveDismissDisabled(busy || childBusy)
        .task { await loadOptions() }
        .task {
            guard !notesOnly else { return }
            lookupAvailability = try? await model.client.giftLookupAvailability()
        }
        .fullScreenCover(isPresented: $lookupOpen) {
            GiftLookupView(model: model, entry: lookupEntry, search: search,
                           onAvailabilityChange: { lookupAvailability = $0 },
                           onPicture: applyPicture, onOffer: applyOffer)
        }
    }

    private var header: some View {
        ZStack {
            if gift == nil && saved == nil {
                VStack(spacing: 6) {
                    Text("\(draft.step.rawValue + 1) of \(GiftStep.allCases.count)")
                        .font(ConfettiFont.caption)
                        .foregroundStyle(ConfettiColor.muted)
                    HStack(spacing: 4) {
                        ForEach(GiftStep.allCases) { step in
                            Capsule()
                                .fill(step.rawValue <= draft.step.rawValue ? theme.accent : ConfettiColor.line)
                                .frame(width: step == draft.step ? 14 : 5, height: 5)
                        }
                    }.accessibilityHidden(true)
                }
            }
            HStack {
                Button { dismiss() } label: { Image(systemName: "xmark") }
                    .buttonStyle(ConfettiButtonStyle(.secondary))
                    .accessibilityLabel("Close")
                    .disabled(busy || childBusy)
                Spacer()
                if gift == nil && saved == nil && draft.canSkip {
                    Button {
                        draft.back()
                        error = nil
                    } label: {
                        Label("Back", systemImage: "chevron.left")
                    }
                    .buttonStyle(ConfettiButtonStyle(.tertiary))
                    .disabled(busy || childBusy)
                }
            }
        }
        .padding(.horizontal, 20)
        .padding(.vertical, 4)
        .frame(maxWidth: 560)
        .frame(maxWidth: .infinity)
    }

    private var footer: some View {
        HStack(spacing: 8) {
            if saved != nil {
                Button("Add another") {
                    draft = GiftSheetDraft()
                    saved = nil
                    savedShelf = []
                    sharedLink = nil
                    clearLinkReview()
                }.buttonStyle(ConfettiButtonStyle(.secondary))
                Spacer(minLength: 0)
                Button("Done") { dismiss() }.buttonStyle(ConfettiButtonStyle())
            } else if gift != nil {
                Button("Cancel") {
                    if notesOnly { dismiss() } else { open(nil) }
                }.buttonStyle(ConfettiButtonStyle(.tertiary))
                Spacer(minLength: 0)
                saveButton("Done", primary: true, enabled: validEdit)
            } else {
                if draft.canSkip {
                    Button("Skip") {
                        if draft.step == .picture { Task { await save() } }
                        else { draft.skip(); error = nil }
                    }
                    .buttonStyle(ConfettiButtonStyle(.tertiary))
                    .disabled(draft.step == .picture && !draft.canSave)
                    Spacer(minLength: 0)
                }
                saveButton(draft.step == .recipient && draft.status == .idea ? "Save idea" : "Save",
                           primary: draft.step == .picture, enabled: draft.canSave)
                if draft.step == .recipient { Spacer(minLength: 0) }
                if draft.step != .picture {
                    Button("Next") { draft.next(); error = nil }
                        .buttonStyle(ConfettiButtonStyle())
                        .disabled(draft.step == .recipient && (!draft.validName || !draft.validLink))
                }
            }
        }
        .disabled(busy || childBusy)
        .padding(.horizontal, 20)
        .padding(.vertical, 8)
        .frame(maxWidth: 560)
        .frame(maxWidth: .infinity)
        .background(ConfettiColor.surface)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("gift-footer")
    }

    private func saveButton(_ title: String, primary: Bool, enabled: Bool) -> some View {
        Button(busy ? "Saving…" : title) { Task { await save() } }
            .buttonStyle(ConfettiButtonStyle(primary ? .primary : .secondary))
            .disabled(!enabled)
    }

    private var validEdit: Bool {
        guard let gift else { return false }
        switch page {
        case .step(.recipient): return draft.validName && (draft.url == (gift.url ?? "") || draft.validLink)
        case .step(.price): return draft.validPrice
        case .details: return notesOnly || details.isValid
        default: return true
        }
    }

    private var editRows: some View {
        ConfettiCard(padding: 12) {
            VStack(spacing: 0) {
                if let gift {
                    ForEach(GiftStep.allCases) { step in
                        let summary = draft.summary(for: step, recipients: gift.recipients(from: model.people),
                                                    holidays: gift.statusHolidays ?? [])
                        Button { open(.step(step)) } label: {
                            row(step.rowTitle, summary: summary, gift: step == .picture ? gift : nil)
                        }
                        .buttonStyle(.plain)
                        .accessibilityIdentifier("gift-edit-\(step)")
                        Divider()
                    }
                }
                Button { open(.details) } label: { row("More details") }.buttonStyle(.plain)
            }
        }
    }

    private func row(_ title: String, summary: String? = nil, gift: Gift? = nil) -> some View {
        HStack(spacing: 10) {
            if let gift { GiftPicture(model: model, gift: gift).frame(width: 38, height: 38) }
            VStack(alignment: .leading, spacing: 3) {
                Text(title).font(ConfettiFont.label)
                if let summary { Text(summary).font(ConfettiFont.detail).foregroundStyle(ConfettiColor.muted) }
            }
            Spacer(minLength: 8)
            Image(systemName: "chevron.right").font(.caption).foregroundStyle(ConfettiColor.muted)
        }
        .frame(minHeight: 44)
        .padding(.vertical, 4)
        .contentShape(Rectangle())
    }

    @ViewBuilder private func fields(_ step: GiftStep) -> some View {
        switch step {
        case .recipient:
            GiftSheetField(title: "Name (required)") {
                TextField("Gift name", text: $draft.name)
                    .accessibilityIdentifier("gift-name")
                    .focused($linkFocus, equals: .name)
            }
            Text("Who is it for?").font(ConfettiFont.label)
            if let eligiblePeople {
                recipientChips(eligiblePeople)
            } else {
                Text("Recipients unavailable while your profile is loading.")
                    .font(ConfettiFont.detail).foregroundStyle(ConfettiColor.muted)
            }
            Divider()
            GiftSheetField(title: "or paste a link") {
                TextField("https://", text: $draft.url)
                    .keyboardType(.URL)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .accessibilityLabel("or paste a link")
                    .accessibilityIdentifier("gift-link")
                    .focused($linkFocus, equals: .url)
                    .submitLabel(.done)
                    .onSubmit { linkFocus = nil }
            }
            .task(id: linkToPreview) { await loadLinkPreview() }
            linkReviewCard.id("link-review")
            if !draft.validLink && draft.url != (gift?.url ?? "") {
                Text("Enter a valid shop link.").font(ConfettiFont.detail).foregroundStyle(ConfettiColor.muted)
            }
        case .store:
            GiftCatalogPicker(model: model, kind: .store, selected: draft.stores, onSelect: toggleStore, busy: $childBusy)
        case .brand:
            GiftCatalogPicker(model: model, kind: .brand, selected: resolvedBrand.map { [$0] } ?? [],
                              suggested: gift == nil ? draft.suggestedBrand(in: brands) : nil,
                              onSelect: { selectBrand($0) }, onClear: { selectBrand(nil) }, busy: $childBusy)
        case .price:
            priceFields
        case .picture:
            GiftPhotoStep(model: model, draft: $draft, brand: resolvedBrand, busy: $childBusy,
                          lookupEntry: gift == nil ? lookupEntry : .hidden,
                          onLookup: { lookupOpen = true })
        }
    }

    private func recipientChips(_ people: [Person]) -> some View {
        LazyVGrid(columns: [GridItem(.adaptive(minimum: 100), spacing: 6, alignment: .leading)], alignment: .leading, spacing: 6) {
            ForEach(people) { person in
                let selected = draft.personIds.contains(person.id)
                Button {
                    if selected { draft.personIds.removeAll { $0 == person.id } }
                    else { draft.personIds.append(person.id) }
                    if draft.personIds.isEmpty && gift?.statusHolidays?.isEmpty != false { draft.occurrenceId = nil }
                } label: {
                    HStack(spacing: 5) {
                        StickerAvatar(name: person.displayName, sticker: StickerImage(dataURI: person.photoUrl),
                                      photoURL: personPhotoURL(person.photoUrl, model: model), size: 24)
                        Text(person.displayName).font(ConfettiFont.label).fixedSize(horizontal: false, vertical: true)
                    }
                    .padding(.horizontal, 6)
                    .frame(minHeight: 44)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(selected ? theme.accentSoft : ConfettiColor.surface, in: RoundedRectangle(cornerRadius: 10))
                    .overlay {
                        RoundedRectangle(cornerRadius: 10)
                            .strokeBorder(selected ? theme.accent : ConfettiColor.line)
                    }
                }
                .buttonStyle(.plain)
                .accessibilityLabel(person.displayName)
                .accessibilityAddTraits(selected ? .isSelected : [])
            }
        }
    }

    private var priceFields: some View {
        let placements = gift?.statusHolidays ?? []
        return VStack(alignment: .leading, spacing: 14) {
            GiftSheetField(title: "Price") {
                HStack {
                    Text("$")
                    TextField("0.00", text: $draft.price)
                        .keyboardType(.decimalPad)
                        .accessibilityLabel("Price")
                }
                .font(ConfettiFont.heading)
            }
            if let suggestedPrice, draft.price.trimmed.isEmpty {
                Text(suggestedPrice).font(ConfettiFont.detail).foregroundStyle(ConfettiColor.muted)
            }
            if !draft.validPrice {
                Text("Enter a nonnegative amount with up to two decimal places.").font(ConfettiFont.detail)
            }
            Text("Status").font(ConfettiFont.label)
            if gift?.statusManagedInHoliday == true {
                Text("Change the status in its holiday plan.").font(ConfettiFont.detail)
            } else {
                if draft.status == .received { Text("Currently received").font(ConfettiFont.detail) }
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 90), spacing: 8)], spacing: 8) {
                    ForEach([GiftStatus.idea, .selected, .purchased], id: \.self) { status in
                        Button { draft.status = status } label: {
                            VStack(spacing: 5) {
                                GiftPicture(model: model, imageURL: nil, state: ClosetState(status: status), brand: resolvedBrand)
                                    .frame(width: 40, height: 40)
                                Text(status.sheetTitle).font(ConfettiFont.label)
                            }
                            .frame(maxWidth: .infinity, minHeight: 82)
                            .background(ConfettiColor.surface, in: RoundedRectangle(cornerRadius: 14))
                            .overlay {
                                RoundedRectangle(cornerRadius: 14)
                                    .strokeBorder(draft.status == status ? theme.accent : ConfettiColor.line)
                            }
                        }
                        .buttonStyle(.plain)
                        .accessibilityAddTraits(draft.status == status ? .isSelected : [])
                    }
                }
            }
            Text("Holiday").font(ConfettiFont.label)
            if !placements.isEmpty && gift?.holidayCanMove != true {
                Text(placements.map(\.name).joined(separator: ", ")).font(ConfettiFont.detail)
            } else {
                Picker("Holiday", selection: $draft.occurrenceId) {
                    if placements.isEmpty { Text("No holiday").tag(nil as Int?) }
                    ForEach(placements.filter { placement in !holidays.contains { $0.id == placement.id } }) {
                        Text($0.name).tag(Optional($0.id))
                    }
                    ForEach(holidays) { Text("\($0.name) · \($0.date.rawValue)").tag(Optional($0.id)) }
                }
                .frame(minHeight: 44)
                .accessibilityIdentifier("gift-holiday")
                .disabled(draft.personIds.isEmpty)
                if draft.personIds.isEmpty {
                    Text("Choose a recipient to add a holiday.").font(ConfettiFont.detail)
                }
            }
        }
    }

    private func savedCard(_ gift: Gift) -> some View {
        let names = gift.recipients(from: model.people)
        return ConfettiCard(fill: theme.accentSoft) {
            VStack(alignment: .leading, spacing: 10) {
                if !names.isEmpty { Text(names.joined(separator: ", ")).font(ConfettiFont.heading) }
                let columns = Array(repeating: GridItem(.flexible(minimum: 0), spacing: 8, alignment: .top),
                                    count: dynamicType.isAccessibilitySize ? 2 : 3)
                LazyVGrid(columns: columns, spacing: 8) {
                    ForEach(savedShelf + [gift]) { item in
                        VStack(spacing: 4) {
                            Color.clear.aspectRatio(1, contentMode: .fit)
                                .overlay { GiftPicture(model: model, gift: item) }
                            Rectangle().fill(theme.accent.opacity(0.45)).frame(height: 4)
                            Text(item.name).font(ConfettiFont.label)
                            if let price = item.salePrice ?? item.price { Text(money(price)).font(ConfettiFont.caption) }
                        }
                        .padding(4)
                        .multilineTextAlignment(.center)
                        .frame(maxWidth: .infinity)
                        .overlay {
                            if item.id == gift.id {
                                RoundedRectangle(cornerRadius: ConfettiRadius.medium).strokeBorder(theme.accent)
                            }
                        }
                    }
                }
            }
        }
    }

    private var resolvedBrand: CatalogEntry? { draft.resolvedBrand(in: brands) }

    private func loadOptions() async {
        guard !notesOnly else { return }
        async let plans = try? model.client.eventPlans()
        async let catalog = try? model.client.catalog(.brand)
        if let binding = try? await model.client.viewerPersonBinding(), !Task.isCancelled {
            eligiblePeople = model.people.filter { $0.id != binding.viewerPersonId }
            if gift == nil { draft.personIds.removeAll { $0 == binding.viewerPersonId } }
        }
        if let result = await catalog, !Task.isCancelled { brands = result }
        if let result = await plans, !Task.isCancelled { holidays = result.filter { !$0.closed } }
    }

    private func toggleStore(_ entry: CatalogEntry) {
        if draft.stores.contains(where: { $0.id == entry.id }) { draft.stores.removeAll { $0.id == entry.id } }
        else { draft.stores.append(entry) }
    }

    private func selectBrand(_ entry: CatalogEntry?) {
        draft.automaticBrand = false
        draft.brand = entry
    }

    private func open(_ target: EditPage?) {
        draft = GiftSheetDraft(gift: gift)
        details = GiftMoreDetailsDraft(gift: gift)
        error = nil
        clearLinkReview()
        page = target
    }

    private func save() async {
        guard !busy, !childBusy, gift == nil ? draft.canSave : validEdit else { return }
        linkFocus = nil
        busy = true
        error = nil
        defer { busy = false }
        do {
            if let gift {
                try await saveEdits(gift)
            } else {
                let imageURL = try await pendingImageURL()
                let result = try await model.client.createGift(GiftCreate(
                    name: draft.name.trimmed, url: draft.normalizedLink, notes: sharedLink?.notes,
                    price: GiftSheetDraft.amount(draft.price),
                    personIds: draft.personIds, status: draft.status, storeIds: draft.stores.map(\.id),
                    brandId: resolvedBrand?.id, occurrenceId: draft.personIds.isEmpty ? nil : draft.occurrenceId,
                    imageUrl: imageURL
                ))
                if let sharedLink { model.acknowledgeSharedGiftLink(sharedLink.id) }
                model.recordGift(result, created: true)
                saved = result
                Task { await model.reload() }
            }
        } catch {
            if (error as? APIError)?.isUnauthorized == true { model.handle(error) }
            else { self.error = error.localizedDescription }
        }
    }

    private func loadSavedShelf(for gift: Gift) async {
        guard let person = draft.personIds.first else { return }
        let holiday = draft.occurrenceId
        let peers = try? await model.client.gifts(limit: 12, personIds: [person])
        guard !Task.isCancelled, saved?.id == gift.id else { return }
        savedShelf = Array((peers?.items ?? []).filter { candidate in
            candidate.id != gift.id &&
                (holiday == nil || candidate.statusHolidays?.contains { $0.id == holiday } == true)
        }.prefix(2))
    }

    private func saveEdits(_ previous: Gift) async throws {
        let original = GiftSheetDraft(gift: previous)
        var update = GiftUpdate()
        switch page {
        case .step(.recipient):
            if draft.name.trimmed != previous.name { update.name = draft.name.trimmed }
            if draft.url != original.url {
                update.url = draft.normalizedLink
                if update.url == nil { update.clearing.insert(.url) }
            }
            if draft.personIds != original.personIds { update.personIds = draft.personIds }
            if draft.imageUrl != original.imageUrl { update.imageUrl = draft.imageUrl }
            if draft.price != original.price { update.price = GiftSheetDraft.amount(draft.price) }
            if draft.stores != original.stores { update.storeIds = draft.stores.map(\.id) }
            if draft.brand != original.brand { update.brandId = draft.brand?.id }
        case .step(.store):
            if draft.stores.map(\.id) != original.stores.map(\.id) { update.storeIds = draft.stores.map(\.id) }
        case .step(.brand):
            if draft.brand?.id != (previous.brandId ?? previous.brand?.id) {
                update.brandId = draft.brand?.id
                if update.brandId == nil { update.clearing.insert(.brandId) }
            }
        case .step(.price):
            if draft.price != original.price {
                update.price = GiftSheetDraft.amount(draft.price)
                if update.price == nil { update.clearing.insert(.price) }
            }
            if draft.status != original.status { update.status = draft.status }
            if draft.occurrenceId != original.occurrenceId { update.occurrenceId = draft.occurrenceId }
        case .step(.picture):
            let imageURL = try await pendingImageURL()
            if imageURL != original.imageUrl {
                update.imageUrl = imageURL
                if imageURL == nil { update.clearing.insert(.imageUrl) }
            }
        case .details: update = details.update(from: previous, notesOnly: notesOnly)
        case nil: return
        }
        var result = try await model.client.updateGift(id: previous.id, update)
        if update.personIds != nil || update.status != nil || update.occurrenceId != nil {
            do {
                result = try await model.client.gift(id: previous.id)
            } catch APIError.server(statusCode: 404, detail: _) {
                onHidden()
                return
            }
        }
        gift = result
        model.recordGift(result)
        onSaved(result)
        if notesOnly { dismiss() } else { open(nil) }
        await model.reload()
    }

    private var linkToPreview: String? {
        let url = draft.normalizedLink
        return url == GiftSheetDraft.normalizedLink(gift?.url ?? "") ? nil : url
    }

    @ViewBuilder private var linkReviewCard: some View {
        if let url = linkToPreview {
            if reviewedURL == url {
                switch linkReview {
                case .loading:
                    ProgressView("Reading link…").font(ConfettiFont.detail)
                case .offered:
                    if let preview {
                        GiftLinkCard(model: model, preview: preview, onConfirm: {
                            draft.confirmLink(preview)
                            if draft.price.trimmed.isEmpty, let amount = preview.price {
                                suggestedPrice = pulledPrice(amount, currency: preview.currency, unsure: preview.priceUnsure != false)
                            }
                            linkReview = .dismissed
                        }, onFix: {
                            linkReview = .dismissed
                            linkFocus = .name
                        })
                    }
                case .refused:
                    ErrorNotice(message: GiftLinkReview.refusalMessage)
                case .dismissed, nil:
                    EmptyView()
                }
            }
        }
    }

    private func loadLinkPreview() async {
        guard let url = linkToPreview else {
            reviewedURL = nil
            linkReview = nil
            preview = nil
            return
        }
        if reviewedURL == url, linkReview != .loading { return }
        reviewedURL = url
        linkReview = .loading
        preview = nil
        do {
            let result: GiftLinkPreview
            if let sharedLink, GiftSheetDraft.normalizedLink(sharedLink.url) == url, let product = sharedLink.product {
                result = GiftLinkPreview(url: url, title: product.title, imageUrl: product.imageURL,
                                         price: product.price, currency: product.currency)
            } else {
                try await Task.sleep(for: .milliseconds(450))
                result = try await model.client.previewGiftLink(url)
            }
            guard !Task.isCancelled, linkToPreview == url else { return }
            preview = result
            linkReview = GiftLinkReview(result)
        } catch {
            guard !Task.isCancelled, linkToPreview == url else { return }
            if (error as? APIError)?.isUnauthorized == true { model.handle(error) }
            else { linkReview = .refused }
        }
    }

    private func clearLinkReview() {
        reviewedURL = nil
        preview = nil
        linkReview = nil
        suggestedPrice = nil
    }

    private var lookupGift: Gift? { saved ?? gift }

    private var lookupEntry: GiftLookupEntry {
        let visible = model.signedIn && (lookupGift != nil || (eligiblePeople != nil && draft.validName))
        return GiftLookupEntry(availability: lookupAvailability, visible: visible)
    }

    @ViewBuilder private func lookupButton(_ label: String) -> some View {
        if lookupEntry != .hidden {
            Button { lookupOpen = true } label: {
                HStack {
                    Label(label, systemImage: "sparkles")
                    if lookupEntry == .premium { PremiumPill() }
                }
            }
            .buttonStyle(ConfettiButtonStyle(.secondary, expands: true))
            .accessibilityIdentifier("gift-lookup")
        }
    }

    private func search() async throws -> GiftLookupResponse {
        if let lookupGift { return try await model.client.lookupGift(id: lookupGift.id) }
        return try await model.client.lookupGift(GiftLookupDraft(
            name: draft.name.trimmed, brandId: resolvedBrand?.id, storeId: draft.stores.first?.id
        ))
    }

    private func applyPicture(_ picture: String) async throws {
        if let lookupGift {
            var update = GiftUpdate()
            update.imageUrl = picture
            try await applyLookupUpdate(lookupGift, update)
        } else {
            draft.pickPicture(picture)
        }
    }

    private func applyOffer(_ offer: GiftLookupOffer) async throws {
        guard let price = usablePulledPrice(offer.price, currency: offer.currency, unsure: offer.priceUnsure) else { return }
        let client = model.client
        let current: Gift?
        if let lookupGift { current = try await client.gift(id: lookupGift.id) }
        else { current = nil }
        let store = switch offer.store {
        case .catalog(let entry): entry
        case .name(let name): try await client.createCatalogEntry(.store, name: name)
        }
        if let current {
            var update = GiftUpdate(price: price)
            let ids = current.stores.map(\.id)
            update.storeIds = ids.contains(store.id) ? ids : ids + [store.id]
            try await applyLookupUpdate(current, update)
        } else {
            draft.pickOffer(price: price, store: store)
            suggestedPrice = nil
        }
    }

    private func applyLookupUpdate(_ previous: Gift, _ update: GiftUpdate) async throws {
        let result = try await model.client.updateGift(id: previous.id, update)
        if saved?.id == previous.id { saved = result }
        else {
            gift = result
            draft = GiftSheetDraft(gift: result)
        }
        model.recordGift(result)
        onSaved(result)
        await model.reload()
    }

    private func pendingImageURL() async throws -> String? {
        if let uploaded = draft.uploadedPhoto { return uploaded }
        guard let photo = draft.photo else { return draft.imageUrl }
        let uploaded = try await model.client.uploadPhoto(jpeg: photo).imageUrl
        draft.uploadedPhoto = uploaded
        return uploaded
    }
}

struct GiftSheetField<Content: View>: View {
    let title: String
    @ViewBuilder let content: () -> Content

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(title).font(ConfettiFont.label)
            content()
                .font(ConfettiFont.body)
                .padding(.horizontal, 10)
                .frame(minHeight: 44)
                .background(ConfettiColor.surface, in: RoundedRectangle(cornerRadius: 9))
                .overlay { RoundedRectangle(cornerRadius: 9).strokeBorder(ConfettiColor.line).allowsHitTesting(false) }
        }
    }
}
