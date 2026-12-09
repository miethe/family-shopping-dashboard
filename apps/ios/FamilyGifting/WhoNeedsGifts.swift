import FamilyGiftingKit
import SwiftUI

struct NativeWhoNeedsGifts: View {
    let model: AppModel
    let eventID: Int
    var onPlanUpdate: (EventPlan) -> Void = { _ in }
    @Environment(\.confettiTheme) private var theme
    @State private var roll: GiftRollCall?
    @State private var selectedID: Int?
    @State private var expanded = false
    @State private var busy = false
    @State private var error: String?
    @State private var receipt: Receipt?
    @State private var showingRecipients = false
    @State private var dropTarget: Int?
    @State private var addingGift: EventGiftTarget?

    private struct Receipt {
        let match: IdeaMatchReceipt
        let message: String
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                if let roll {
                    contents(roll)
                } else if let error {
                    ErrorNotice(message: error)
                    Button("Try again") { Task { await load() } }
                        .buttonStyle(ConfettiButtonStyle(.secondary))
                } else {
                    ProgressView("Gathering your gifts…")
                }
            }
            .padding(16)
            .frame(maxWidth: 740)
            .frame(maxWidth: .infinity, alignment: .top)
        }
        .safeAreaInset(edge: .bottom) {
            if let roll {
                dock(roll)
            }
        }
        .foregroundStyle(ConfettiColor.ink)
        .background(theme.paper)
        .task(id: eventID) { await load() }
        .refreshable { await load() }
        .sheet(isPresented: $showingRecipients, onDismiss: { Task { await load() } }) {
            NativeEventRecipients(model: model, eventID: eventID, onUpdate: onPlanUpdate)
        }
        .sheet(item: $addingGift, onDismiss: { Task { await load() } }) { target in
            AddEventGiftSheet(model: model, target: target)
        }
    }

    private func selected(in roll: GiftRollCall) -> UnmatchedIdea? {
        roll.ideas.first { $0.id == selectedID }
    }

    @ViewBuilder private func contents(_ roll: GiftRollCall) -> some View {
        let idea = selected(in: roll)
        let matching = idea != nil && !roll.closed
        let needing = roll.people.filter { $0.remaining > 0 }.count
        Text("Who needs gifts?").font(ConfettiFont.display).accessibilityAddTraits(.isHeader)
        if !roll.people.isEmpty {
            Text(needing == 1
                 ? "1 person still needs a gift · \(roll.people.count - needing) done"
                 : "\(needing) people still need gifts · \(roll.people.count - needing) done")
                .font(ConfettiFont.body)
            Text("Surprises for you stay hidden.")
                .font(ConfettiFont.detail).foregroundStyle(ConfettiColor.muted)
        }
        ConfettiCard {
            VStack(alignment: .leading, spacing: 6) {
                Text(matching ? "Who is it for?" : roll.people.isEmpty ? "No recipients yet" : "Who still needs something")
                    .font(ConfettiFont.heading).accessibilityAddTraits(.isHeader)
                if roll.people.isEmpty {
                    if roll.closed {
                        Text("Reopen the Event plan to add recipients.").font(ConfettiFont.detail)
                        NavigationLink("Open Event plan") {
                            NativeEventPlanView(model: model, route: .plan(eventID), onUpdate: onPlanUpdate)
                        }
                        .buttonStyle(ConfettiButtonStyle(.secondary))
                    } else {
                        Text("Add people to Event plan recipients to start your roll call.").font(ConfettiFont.detail)
                        Button("Add Event plan recipients", systemImage: "person.badge.plus") {
                            showingRecipients = true
                        }
                        .buttonStyle(ConfettiButtonStyle(.primary, expands: true))
                    }
                }
                ForEach(roll.people) { person in
                    recipient(person, in: roll)
                    if !matching && !roll.closed && !model.fixture && person.remaining > 0 {
                        AddEventGiftButton(target: EventGiftTarget(
                            eventID: eventID, eventName: roll.name,
                            personID: person.personId, personName: person.personName
                        )) { addingGift = $0 }
                    }
                    if person.id != roll.people.last?.id { Divider() }
                }
            }
        }
    }

    @ViewBuilder private func recipient(_ person: RollCallPerson, in roll: GiftRollCall) -> some View {
        if let idea = selected(in: roll), !roll.closed && person.remaining > 0 {
            Button { Task { await assign(idea, to: person) } } label: {
                row(person)
                    .background(theme.accentSoft, in: RoundedRectangle(cornerRadius: 12))
            }
            .buttonStyle(.plain)
            .disabled(busy)
        } else if canMatch(in: roll) && person.remaining > 0 {
            row(person)
                .background(dropTarget == person.id ? theme.accentSoft : .clear,
                            in: RoundedRectangle(cornerRadius: 12))
                .dropDestination(for: EventDragItem.self) { items, _ in
                    guard !busy, items.count == 1, let item = items.first,
                          item.kind == .idea, item.eventID == eventID,
                          let idea = roll.ideas.first(where: { $0.id == item.itemID }) else { return false }
                    Task { await assign(idea, to: person) }
                    return true
                } isTargeted: { targeted in
                    if targeted { dropTarget = person.id }
                    else if dropTarget == person.id { dropTarget = nil }
                }
        } else {
            row(person).opacity(selected(in: roll) == nil ? 1 : 0.65)
        }
    }

    private func canMatch(in roll: GiftRollCall) -> Bool {
        !busy && !roll.closed && !roll.ideas.isEmpty && roll.people.contains { $0.remaining > 0 }
    }

    private func row(_ person: RollCallPerson) -> some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 8) {
                personName(person)
                Spacer(minLength: 4)
                pips(person)
                state(person)
            }
            VStack(alignment: .leading, spacing: 6) {
                personName(person)
                HStack {
                    pips(person)
                    Spacer()
                    state(person)
                }
            }
        }
        .padding(.horizontal, 6)
        .frame(minHeight: ConfettiSpacing.touchTarget)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
    }

    private func personName(_ person: RollCallPerson) -> some View {
        HStack(spacing: 6) {
            StickerAvatar(name: person.personName, sticker: StickerImage(dataURI: person.photoUrl),
                          photoURL: personPhotoURL(person.photoUrl, model: model), size: 32)
                .accessibilityHidden(true)
            Text(person.personName).font(ConfettiFont.label)
        }
    }

    private func pips(_ person: RollCallPerson) -> some View {
        let slots = max(person.bought, person.target)
        let rings = min(person.remaining, person.ideas)
        return HStack(spacing: 4) {
            ForEach(0..<min(slots, 8), id: \.self) { index in
                let bought = index < person.bought
                let idea = !bought && index < person.bought + rings
                Circle()
                    .fill(bought ? theme.accent : Color.clear)
                    .overlay(Circle().strokeBorder(bought || idea ? theme.accent : ConfettiColor.muted, lineWidth: idea ? 2 : 1))
                    .frame(width: 10, height: 10)
            }
            if slots > 8 { Text("+\(slots - 8)").font(ConfettiFont.caption) }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(person.bought) bought, \(person.ideas) ideas, target \(person.target)")
    }

    private func state(_ person: RollCallPerson) -> some View {
        let saved = model.gifts.ideas(for: person.personId, notIn: eventID).count
        let label = person.remaining == 0 ? "Done"
            : person.bought == 0 && person.ideas == 0
                ? (saved == 0 ? "Nothing yet" : "\(saved) \(saved == 1 ? "idea" : "ideas") saved")
                : "\(person.remaining) to go"
        return Text(label).font(ConfettiFont.caption)
            .foregroundStyle(person.remaining == 0 ? ConfettiColor.green : ConfettiColor.muted)
    }

    private func dock(_ roll: GiftRollCall) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            if let receipt {
                HStack(spacing: 8) {
                    Text(receipt.message).font(ConfettiFont.detail)
                    Spacer(minLength: 0)
                    Button("Undo") { Task { await undo(receipt) } }
                        .frame(minHeight: ConfettiSpacing.touchTarget)
                        .disabled(busy || roll.closed)
                    Button { self.receipt = nil; error = nil } label: {
                        Image(systemName: "xmark").frame(width: 44, height: 44)
                    }
                    .accessibilityLabel("Dismiss notification")
                    .disabled(busy)
                }
            }
            if let error { ErrorNotice(message: error) }
            HStack {
                Text(roll.ideas.count == 1 ? "1 idea with no one" : "\(roll.ideas.count) ideas with no one")
                    .font(ConfettiFont.subheading)
                Spacer()
                if selected(in: roll) == nil && !roll.ideas.isEmpty {
                    Button { expanded.toggle() } label: {
                        Image(systemName: expanded ? "chevron.down" : "chevron.up").frame(width: 44, height: 44)
                    }
                    .accessibilityLabel(expanded ? "Collapse ideas" : "Expand ideas")
                }
            }
            if let idea = selected(in: roll) {
                HStack(spacing: 8) {
                    picture(idea)
                    ideaTitle(idea)
                    Spacer(minLength: 0)
                    Button { selectedID = nil; error = nil } label: {
                        Image(systemName: "xmark").frame(width: 44, height: 44)
                    }
                    .disabled(busy)
                    .accessibilityLabel("Cancel matching")
                }
            } else if !roll.ideas.isEmpty {
                if expanded && canMatch(in: roll) {
                    Text("Drag an idea to a person, or tap to match.")
                        .font(ConfettiFont.caption)
                        .foregroundStyle(ConfettiColor.muted)
                }
                ScrollView(.horizontal) {
                    HStack(alignment: .top, spacing: 8) {
                        ForEach(roll.ideas) { idea in
                            ideaTile(idea, enabled: canMatch(in: roll))
                        }
                    }
                }
            }
        }
        .padding(12)
        .background((selected(in: roll) == nil ? theme.paper : ConfettiColor.pink), in: RoundedRectangle(cornerRadius: 17))
        .overlay(RoundedRectangle(cornerRadius: 17).strokeBorder(ConfettiColor.line))
        .frame(maxWidth: 740)
        .padding(.horizontal, 16)
        .padding(.bottom, 6)
        .background(theme.paper)
    }

    @ViewBuilder private func ideaTile(_ idea: UnmatchedIdea, enabled: Bool) -> some View {
        let tile = Button { selectedID = idea.id; error = nil } label: {
            VStack(alignment: .leading, spacing: 4) {
                picture(idea)
                if expanded { ideaTitle(idea) }
            }
            .frame(width: expanded ? 94 : 44, alignment: .leading)
        }
        .buttonStyle(.plain)
        .accessibilityLabel("Match \(idea.name)")
        if enabled {
            tile.draggable(EventDragItem(kind: .idea, eventID: eventID, itemID: idea.id))
        } else {
            tile.disabled(true)
        }
    }

    private func picture(_ idea: UnmatchedIdea) -> some View {
        Group {
            if let url = giftImageURL(idea.imageUrl, model: model) {
                ConfettiRemoteImage(url: url) { Image(systemName: "lightbulb") }
            } else {
                Image(systemName: "lightbulb")
            }
        }
        .frame(width: 44, height: 44)
        .background(ConfettiColor.butter, in: RoundedRectangle(cornerRadius: 9))
        .clipShape(RoundedRectangle(cornerRadius: 9))
        .accessibilityHidden(true)
    }

    private func ideaTitle(_ idea: UnmatchedIdea) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(idea.name).font(ConfettiFont.label)
            if let price = idea.price { Text(money(price)).font(ConfettiFont.caption) }
        }
    }

    private func load() async {
        guard !busy else { return }
        busy = true
        defer { busy = false }
        error = nil
        do {
            try await refresh()
        } catch {
            guard !Task.isCancelled else { return }
            self.error = eventError(error, model: model)
        }
    }

    private func refresh() async throws {
        let result = try await model.client.giftRollCall(eventID: eventID)
        try Task.checkCancellation()
        roll = result
        if result.closed || selected(in: result) == nil { selectedID = nil }
    }

    private func assign(_ idea: UnmatchedIdea, to person: RollCallPerson) async {
        guard !busy else { return }
        busy = true
        dropTarget = nil
        defer { busy = false }
        error = nil
        do {
            let match = try await model.client.matchIdea(eventID: eventID, giftID: idea.id, personID: person.id)
            receipt = Receipt(match: match, message: "\(idea.name) matched to \(person.personName).")
            selectedID = nil
            expanded = false
            try await refresh()
        } catch {
            errorMessage(error)
        }
    }

    private func undo(_ matched: Receipt) async {
        guard !busy else { return }
        busy = true
        defer { busy = false }
        error = nil
        do {
            try await model.client.undoIdeaMatch(eventID: eventID, receipt: matched.match)
            receipt = nil
            try await refresh()
        } catch {
            errorMessage(error)
        }
    }

    private func errorMessage(_ error: Error) {
        guard !Task.isCancelled else { return }
        self.error = eventError(error, model: model)
    }
}
