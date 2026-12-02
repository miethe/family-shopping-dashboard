import FamilyGiftingKit
import SwiftUI

struct NativePresentCloset: View {
    let model: AppModel
    let eventID: Int
    @Environment(\.confettiTheme) private var theme
    @State private var closet: ClosetPlan?
    @State private var error: String?
    @State private var mode = ClosetMode.shelves
    @State private var state: ClosetState?
    @State private var personID: Int?
    @State private var selection: Present?

    private enum ClosetMode: String, CaseIterable {
        case shelves = "Shelves"
        case grid = "Photo grid"
    }

    private struct Present: Identifiable {
        let gift: ClosetGift
        let shelf: ClosetShelf
        var id: Int { gift.id }
    }

    private let shelfFilters: [ClosetState] = [.toBuy, .bought, .wrapped]
    private let ownNote = "Surprises for you stay hidden."

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                if let closet {
                    contents(closet)
                } else if let error {
                    ErrorNotice(message: error)
                    Button("Try again") { Task { await load() } }
                        .buttonStyle(ConfettiButtonStyle(.secondary))
                } else {
                    ProgressView("Gathering your gifts…")
                }
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 12)
            .frame(maxWidth: 780)
            .frame(maxWidth: .infinity, alignment: .top)
        }
        .foregroundStyle(ConfettiColor.ink)
        .background(theme.paper)
        .navigationTitle("Present Closet")
        .navigationBarTitleDisplayMode(.inline)
        .task(id: eventID) { await load() }
        .refreshable { await load() }
        .sheet(item: $selection) { present in
            NavigationStack {
                ScrollView {
                    VStack(alignment: .leading, spacing: 12) {
                        artwork(present.gift, shelf: present.shelf, photo: false, aspect: 1.4)
                        Text(present.gift.closetTitle).font(ConfettiFont.heading)
                        cardMeta(present)
                        statusStrip(present.gift.state)
                        if let value = present.gift.url, let url = storeURL(value) {
                            Link("Open link", destination: url)
                                .frame(minHeight: ConfettiSpacing.touchTarget)
                        }
                    }
                    .padding(20)
                    .frame(maxWidth: 520)
                    .frame(maxWidth: .infinity)
                }
                .foregroundStyle(ConfettiColor.ink)
                .background(theme.paper)
                .navigationTitle("Selected present")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar { Button("Done") { selection = nil } }
            }
        }
    }

    @ViewBuilder private func contents(_ closet: ClosetPlan) -> some View {
        let shelves = closet.shelves.filter { mode == .shelves || personID == nil || $0.id == personID }
        let presents = shelves.flatMap { shelf in filteredGifts(shelf).map { Present(gift: $0, shelf: shelf) } }
        let otherShelves = shelves.filter { !$0.isOwn }
        let onlyOwn = mode == .grid && personID != nil && shelves.contains(where: \.isOwn)

        Text(closet.name).font(ConfettiFont.subheading)
        Text(closet.date.date.formatted(.dateTime.month(.abbreviated).day().year()))
            .font(ConfettiFont.detail).foregroundStyle(ConfettiColor.muted)
        if !otherShelves.isEmpty {
            Text(totals(presents.filter { !$0.shelf.isOwn }.map(\.gift))).font(ConfettiFont.label)
        }
        if onlyOwn {
            Text(ownNote).font(ConfettiFont.detail).foregroundStyle(ConfettiColor.muted)
        }

        NavigationLink {
            NativeWhoNeedsGifts(model: model, eventID: eventID)
        } label: {
            Label("Who needs gifts?", systemImage: "checklist")
        }
        .buttonStyle(ConfettiButtonStyle(.secondary))

        Picker("Closet view", selection: $mode) {
            ForEach(ClosetMode.allCases, id: \.self) { Text($0.rawValue).tag($0) }
        }
        .pickerStyle(.segmented)
        .frame(minHeight: 44)
        .onChange(of: mode) { _, next in
            if next == .shelves, let state, !shelfFilters.contains(state) { self.state = nil }
        }

        if mode == .shelves {
            ScrollView(.horizontal) {
                HStack(spacing: 5) {
                    filterChip(nil)
                    ForEach(shelfFilters, id: \.self) { filterChip($0) }
                }
            }
            .scrollIndicators(.hidden)
            ForEach(shelves) { shelf in
                let gifts = filteredGifts(shelf)
                if state == nil || shelf.isOwn || !gifts.isEmpty { shelfView(shelf, gifts: gifts) }
            }
            if shelves.isEmpty { Text("No recipients yet.").font(ConfettiFont.detail) }
            if state != nil && presents.isEmpty {
                Text("No presents match this filter.").font(ConfettiFont.detail)
            }
        } else {
            HStack(spacing: 6) {
                Picker("People", selection: $personID) {
                    Text("Everyone").tag(nil as Int?)
                    ForEach(closet.shelves) { Text($0.personName).tag(Optional($0.id)) }
                }
                .pickerStyle(.menu)
                .frame(minHeight: 44)
                .background(ConfettiColor.subtle, in: RoundedRectangle(cornerRadius: 12))
                Picker("State", selection: $state) {
                    Text("All states").tag(nil as ClosetState?)
                    ForEach(ClosetState.allCases, id: \.self) { Text($0.title).tag(Optional($0)) }
                }
                .pickerStyle(.menu)
                .frame(minHeight: 44)
                .background(ConfettiColor.subtle, in: RoundedRectangle(cornerRadius: 12))
            }
            LazyVGrid(columns: columns(2), alignment: .leading, spacing: 8) {
                ForEach(presents) { present in
                    Button { selection = present } label: { gridCard(present) }
                        .buttonStyle(.plain)
                }
            }
            if presents.isEmpty && !onlyOwn { Text("No presents match this view.").font(ConfettiFont.detail) }
        }
    }

    private func filterChip(_ filter: ClosetState?) -> some View {
        Button {
            state = filter
        } label: {
            Text(filter?.title ?? "All")
                .font(ConfettiFont.detail)
                .padding(.horizontal, 10)
                .frame(minHeight: 44)
                .foregroundStyle(state == filter ? ConfettiColor.white : ConfettiColor.ink)
                .background(state == filter ? ConfettiColor.ink : ConfettiColor.subtle,
                            in: RoundedRectangle(cornerRadius: 12))
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(state == filter ? .isSelected : [])
    }

    private func shelfView(_ shelf: ClosetShelf, gifts: [ClosetGift]) -> some View {
        let color = shelfColor(shelf)
        return VStack(alignment: .leading, spacing: 5) {
            HStack {
                avatar(shelf, size: 34)
                Text(shelf.personName).font(ConfettiFont.subheading).accessibilityAddTraits(.isHeader)
                Spacer(minLength: 4)
                Text(shelf.isOwn ? ownNote : totals(gifts))
                    .font(ConfettiFont.caption)
                    .multilineTextAlignment(.trailing)
                    .foregroundStyle(ConfettiColor.muted)
            }
            .padding(.horizontal, 9)
            LazyVGrid(columns: columns(4, spacing: 0), alignment: .leading, spacing: 8) {
                ForEach(gifts) { gift in
                    Button { selection = Present(gift: gift, shelf: shelf) } label: {
                        VStack(spacing: 3) {
                            artwork(gift, shelf: shelf, photo: false, aspect: 1)
                                .padding(.horizontal, 6)
                            Rectangle().fill(color).frame(height: 6).accessibilityHidden(true)
                            Text(gift.closetTitle).font(ConfettiFont.label)
                            Text(gift.closetPrice).font(ConfettiFont.caption)
                                .foregroundStyle(ConfettiColor.muted)
                        }
                        .multilineTextAlignment(.center)
                        .frame(maxWidth: .infinity, minHeight: 44, alignment: .top)
                        .accessibilityElement(children: .combine)
                        .accessibilityHint(gift.state.title)
                    }
                    .buttonStyle(.plain)
                }
            }
        }
        .padding(.vertical, 8)
        .background(ConfettiColor.white, in: RoundedRectangle(cornerRadius: 18))
        .background(color, in: RoundedRectangle(cornerRadius: 18))
        .overlay {
            RoundedRectangle(cornerRadius: 18).fill(color.opacity(0.14)).allowsHitTesting(false)
        }
        .overlay { RoundedRectangle(cornerRadius: 18).strokeBorder(color).allowsHitTesting(false) }
    }

    private func gridCard(_ present: Present) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            artwork(present.gift, shelf: present.shelf, photo: true, aspect: 4.0 / 3)
            Text(present.gift.closetTitle).font(ConfettiFont.subheading)
            cardMeta(present)
            statusStrip(present.gift.state)
        }
        .padding(7)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(ConfettiColor.white, in: RoundedRectangle(cornerRadius: 15))
        .overlay { RoundedRectangle(cornerRadius: 15).strokeBorder(ConfettiColor.line) }
    }

    private func cardMeta(_ present: Present) -> some View {
        ViewThatFits(in: .horizontal) {
            HStack { personTag(present.shelf); Spacer(minLength: 4); Text(present.gift.closetPrice) }
            VStack(alignment: .leading, spacing: 3) { personTag(present.shelf); Text(present.gift.closetPrice) }
        }
        .font(ConfettiFont.caption)
    }

    private func personTag(_ shelf: ClosetShelf) -> some View {
        HStack(spacing: 3) {
            avatar(shelf, size: 21)
            Text(shelf.personName)
        }
        .padding(3)
        .background(shelfColor(shelf), in: RoundedRectangle(cornerRadius: 8))
    }

    private func avatar(_ shelf: ClosetShelf, size: CGFloat) -> some View {
        StickerAvatar(name: shelf.personName, sticker: StickerImage(dataURI: shelf.photoUrl),
                      photoURL: personPhotoURL(shelf.photoUrl, model: model), size: size)
            .accessibilityHidden(true)
    }

    private func artwork(_ gift: ClosetGift, shelf: ClosetShelf, photo: Bool, aspect: CGFloat) -> some View {
        let color = shelfColor(shelf)
        return RoundedRectangle(cornerRadius: 10)
            .fill(color.opacity(0.55))
            .aspectRatio(aspect, contentMode: .fit)
            .overlay {
                GeometryReader { geometry in
                    let side = min(geometry.size.width, geometry.size.height)
                    ZStack(alignment: .bottomTrailing) {
                        if !photo && gift.state == .idea {
                            Image(systemName: "lightbulb")
                                .font(.system(size: side * 0.4))
                                .frame(maxWidth: .infinity, maxHeight: .infinity)
                                .foregroundStyle(ConfettiColor.purple)
                                .background(ConfettiColor.lavender)
                                .overlay {
                                    RoundedRectangle(cornerRadius: 10)
                                        .strokeBorder(ConfettiColor.purple.opacity(0.5), style: StrokeStyle(lineWidth: 1.5, dash: [3, 3]))
                                }
                        } else if !photo && (gift.state == .wrapped || gift.state == .given) {
                            Image(systemName: "gift")
                                .font(.system(size: side * 0.61))
                                .frame(maxWidth: .infinity, maxHeight: .infinity)
                            Image(systemName: gift.state == .given ? "checkmark" : "tag")
                                .font(.system(size: min(18, side * 0.2), weight: .bold))
                                .padding(4)
                                .background(ConfettiColor.paper, in: RoundedRectangle(cornerRadius: 4))
                                .padding(3)
                        } else {
                            productPhoto(gift)
                                .frame(width: geometry.size.width, height: geometry.size.height)
                                .opacity(!photo && gift.state == .toBuy ? 0.46 : 1)
                            if !photo && gift.state == .toBuy {
                                Image(systemName: "cart").font(.caption2).padding(4)
                                    .background(ConfettiColor.selected, in: RoundedRectangle(cornerRadius: 4))
                            }
                        }
                    }
                    .frame(width: geometry.size.width, height: geometry.size.height)
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: 10))
            .accessibilityHidden(true)
    }

    @ViewBuilder private func productPhoto(_ gift: ClosetGift) -> some View {
        if let url = giftImageURL(gift.imageUrl, model: model) {
            ConfettiRemoteImage(url: url) { Image(systemName: "gift") }
        } else {
            Image(systemName: "gift")
        }
    }

    private func statusStrip(_ state: ClosetState) -> some View {
        Label(state.title, systemImage: state.icon)
            .font(ConfettiFont.label)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(5)
            .foregroundStyle(state.ink)
            .background(state.fill, in: RoundedRectangle(cornerRadius: 6))
    }

    private func filteredGifts(_ shelf: ClosetShelf) -> [ClosetGift] {
        shelf.gifts.filter { state == nil || $0.state == state }
    }

    private func columns(_ count: Int, spacing: CGFloat = 8) -> [GridItem] {
        Array(repeating: GridItem(.flexible(minimum: 0), spacing: spacing, alignment: .top), count: count)
    }

    private func shelfColor(_ shelf: ClosetShelf) -> Color {
        let colors = [ConfettiColor.pink, ConfettiColor.mint, ConfettiColor.butter, ConfettiColor.lavender, ConfettiColor.blue]
        return colors[shelf.id % colors.count]
    }

    private func totals(_ gifts: [ClosetGift]) -> String {
        let count = gifts.reduce(0) { $0 + $1.quantity }
        let cost = gifts.reduce(Decimal.zero) { $0 + ($1.price ?? .zero) * Decimal($1.quantity) }
        return "\(count) \(count == 1 ? "gift" : "gifts") · \(money(cost))"
    }

    private func load() async {
        do {
            let result = try await model.client.closet(id: eventID)
            guard !Task.isCancelled else { return }
            closet = result
            error = nil
            if let personID, !result.shelves.contains(where: { $0.id == personID }) { self.personID = nil }
            if let selection {
                self.selection = result.shelves.lazy.compactMap { shelf in
                    shelf.gifts.first(where: { $0.id == selection.id }).map { Present(gift: $0, shelf: shelf) }
                }.first
            }
        } catch {
            guard !Task.isCancelled else { return }
            selection = nil
            closet = nil
            self.error = eventError(error, model: model)
        }
    }
}

private extension ClosetGift {
    var closetTitle: String { quantity > 1 ? "\(name) × \(quantity)" : name }
    var closetPrice: String { price.map(money) ?? "Price unknown" }
}

private extension ClosetState {
    var title: String {
        switch self {
        case .idea: "Idea"
        case .toBuy: "To buy"
        case .bought: "Bought"
        case .wrapped: "Wrapped"
        case .given: "Given"
        }
    }

    var icon: String {
        switch self {
        case .idea: "lightbulb"
        case .toBuy: "cart"
        case .wrapped: "gift"
        case .bought, .given: "checkmark"
        }
    }

    var ink: Color {
        switch self {
        case .idea: ConfettiColor.purple
        case .toBuy: ConfettiColor.ochre
        case .bought: ConfettiColor.purchasedInk
        case .wrapped, .given: ConfettiColor.green
        }
    }

    var fill: Color {
        switch self {
        case .idea: ConfettiColor.lavender
        case .toBuy: ConfettiColor.selected
        case .bought: ConfettiColor.purchased
        case .wrapped, .given: ConfettiColor.received
        }
    }
}
