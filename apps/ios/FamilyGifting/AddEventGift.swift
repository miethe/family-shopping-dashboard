import FamilyGiftingKit
import SwiftUI

/// The person and event a "+ Add a gift" action plans for.
struct EventGiftTarget: Identifiable, Hashable {
    let eventID: Int
    let eventName: String
    let personID: Int
    let personName: String
    var id: String { "\(eventID)-\(personID)" }
}

/// Plans a gift for one person in one event: pick one of their ideas, or save a new one.
struct AddEventGiftSheet: View {
    let model: AppModel
    let target: EventGiftTarget
    var onPlaced: () -> Void = {}
    @Environment(\.dismiss) private var dismiss
    @Environment(\.confettiTheme) private var theme
    @State private var busy = false
    @State private var error: String?
    @State private var creating = false

    @State private var ideas: [Gift] = []
    @State private var loading = true

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    Text("A gift for \(target.personName)").font(ConfettiFont.display)
                        .accessibilityAddTraits(.isHeader)
                    Text("Pick one of \(target.personName)’s ideas to put it in \(target.eventName).")
                        .font(ConfettiFont.body).foregroundStyle(ConfettiColor.muted)
                    if let error { ErrorNotice(message: error) }
                    Button("New idea for \(target.personName)", systemImage: "plus") { creating = true }
                        .buttonStyle(ConfettiButtonStyle(.primary, expands: true))
                        .disabled(busy)
                        .accessibilityIdentifier("add-event-gift-new")
                    if loading {
                        ProgressView("Loading ideas")
                    } else if ideas.isEmpty && error == nil {
                        ConfettiCard {
                            ConfettiEmptyState(
                                title: "No ideas for \(target.personName) yet",
                                message: "Save a new idea and it goes straight into \(target.eventName).",
                                systemImage: "lightbulb"
                            )
                        }
                    } else if !ideas.isEmpty {
                        Text("\(target.personName)’s ideas").font(ConfettiFont.heading)
                            .accessibilityAddTraits(.isHeader)
                        ForEach(ideas) { gift in ideaRow(gift) }
                    }
                }
                .padding(20)
                .frame(maxWidth: 700)
                .frame(maxWidth: .infinity)
            }
            .foregroundStyle(ConfettiColor.ink)
            .background(theme.paper)
            .navigationTitle("Add a gift")
            .navigationBarTitleDisplayMode(.inline)
            .task(id: target.id) {
                loading = true
                defer { loading = false }
                do {
                    ideas = try await model.client.eventIdeas(for: target.personID)
                } catch {
                    if !Task.isCancelled { self.error = eventError(error, model: model) }
                }
            }
            .toolbar {
                ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } }
            }
            .sheet(isPresented: $creating, onDismiss: {
                // A new idea is created already placed in this event; refresh both views.
                Task {
                    await model.reload()
                    onPlaced()
                }
            }) {
                GiftSheet(model: model, presetPersonID: target.personID, presetOccurrenceID: target.eventID)
            }
        }
    }

    private func ideaRow(_ gift: Gift) -> some View {
        Button { Task { await place(gift) } } label: {
            ConfettiCard {
                HStack(spacing: 12) {
                    GiftPicture(model: model, gift: gift).frame(width: 48, height: 48)
                    VStack(alignment: .leading, spacing: 4) {
                        Text(gift.name).font(ConfettiFont.subheading)
                            .fixedSize(horizontal: false, vertical: true)
                        if let price = gift.salePrice ?? gift.price {
                            Text(money(price)).font(ConfettiFont.caption).foregroundStyle(ConfettiColor.muted)
                        }
                    }
                    Spacer(minLength: 4)
                    Image(systemName: "plus.circle.fill").font(.title2).foregroundStyle(theme.accent)
                        .accessibilityHidden(true)
                }
                .frame(minHeight: ConfettiSpacing.touchTarget)
            }
        }
        .buttonStyle(.plain)
        .disabled(busy)
        .accessibilityLabel("Add \(gift.name) to \(target.eventName)")
    }

    private func place(_ gift: Gift) async {
        guard !busy else { return }
        busy = true
        error = nil
        defer { busy = false }
        do {
            var update = GiftUpdate()
            update.occurrenceId = target.eventID
            update.addOnly = true
            _ = try await model.client.updateGift(id: gift.id, update)
            await finish()
        } catch {
            self.error = eventError(error, model: model)
        }
    }

    private func finish() async {
        await model.reload()
        onPlaced()
        dismiss()
    }
}

/// The small "+ Add a gift" action shown on envelopes and roll-call rows.
struct AddEventGiftButton: View {
    let target: EventGiftTarget
    let action: (EventGiftTarget) -> Void

    var body: some View {
        Button("Add a gift", systemImage: "plus") { action(target) }
            .buttonStyle(ConfettiButtonStyle(.secondary))
            .accessibilityLabel("Add a gift for \(target.personName)")
            .accessibilityIdentifier("add-event-gift-\(target.personID)")
    }
}
