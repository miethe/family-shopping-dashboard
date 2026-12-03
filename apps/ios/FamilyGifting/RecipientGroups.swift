import FamilyGiftingKit
import SwiftUI

private struct GroupTone {
    let ink: Color
    let paper: Color

    static let palette = [
        Self(ink: ConfettiColor.cranberry, paper: ConfettiColor.christmasAccentSoft),
        Self(ink: ConfettiColor.ochre, paper: ConfettiColor.selected),
        Self(ink: ConfettiColor.green, paper: ConfettiColor.mint),
        Self(ink: ConfettiColor.purple, paper: ConfettiColor.lavender),
        Self(ink: ConfettiColor.christmasDoorShadow, paper: ConfettiColor.christmasDoor),
        Self(ink: ConfettiColor.purchasedInk, paper: ConfettiColor.blue),
    ]

    static func at(_ index: Int) -> Self { palette[index % palette.count] }
}

private func budgetLabel(_ spent: Decimal, _ target: Decimal?, cap: Bool = false) -> String {
    guard let target else { return money(spent) }
    return "\(money(spent)) / \(money(target))\(cap ? " cap" : "")"
}

private struct GroupMeter: View {
    struct Fill {
        let amount: Decimal
        let color: Color
    }

    let fills: [Fill]
    let target: Decimal?
    var track = ConfettiColor.line

    var body: some View {
        let limit = target ?? 0
        let capacity = limit > 0 ? limit : max(fills.reduce(0) { $0 + $1.amount }, 1)
        GeometryReader { proxy in
            HStack(spacing: 0) {
                ForEach(fills.indices, id: \.self) { index in
                    Rectangle().fill(fills[index].color)
                        .frame(width: proxy.size.width * NSDecimalNumber(decimal: fills[index].amount / capacity).doubleValue)
                }
            }
        }
        .frame(height: 7)
        .background(track)
        .clipShape(Capsule())
        .accessibilityHidden(true)
    }

    init(fills: [Fill], target: Decimal?, track: Color = ConfettiColor.line) {
        self.fills = fills
        self.target = target
        self.track = track
    }

    init(_ progress: GroupProgress, target: Decimal?, tone: GroupTone, track: Color = ConfettiColor.line) {
        self.init(fills: [.init(amount: progress.spent, color: tone.ink),
                          .init(amount: progress.planned, color: ConfettiColor.lavender)],
                  target: target, track: track)
    }
}

private struct GroupPips: View {
    let bought: Int
    var planned = 0
    let target: Int?
    let tone: Color

    var body: some View {
        let slots = target ?? max(1, bought + planned)
        HStack(spacing: 3) {
            ForEach(0..<min(8, slots), id: \.self) { index in
                let filled = index < bought
                let reserved = index < bought + planned
                Circle().fill(filled ? tone : reserved ? ConfettiColor.lavender : Color.clear)
                    .overlay(Circle().strokeBorder(reserved ? tone : ConfettiColor.line))
                    .frame(width: 8, height: 8)
            }
            if slots > 8 {
                Text("+\(slots - 8)").font(ConfettiFont.caption)
            }
        }
        .accessibilityHidden(true)
    }
}

struct NativeRecipientGroups: View {
    let model: AppModel
    let eventID: Int
    var budgets = false
    let switchBudgetView: () -> Void
    @Environment(\.confettiTheme) private var theme
    @State private var plan: RecipientGroupsPlan?
    @State private var error: String?
    @State private var creating = false
    @State private var selectedGroupID: String?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                if let error {
                    ErrorNotice(message: error)
                    Button("Try again") { Task { await load() } }
                        .buttonStyle(ConfettiButtonStyle(.secondary))
                }
                if let plan {
                    content(plan)
                } else if error == nil {
                    ProgressView("Gathering your gifts…")
                }
            }
            .padding(16)
            .frame(maxWidth: 760)
            .frame(maxWidth: .infinity, alignment: .top)
        }
        .foregroundStyle(ConfettiColor.ink)
        .background(theme.paper)
        .task(id: eventID) { await load() }
        .refreshable { await load() }
        .sheet(isPresented: $creating) {
            if let plan {
                NativeGroupCreator(model: model, eventID: eventID, candidates: plan.candidates) { self.plan = $0 }
            }
        }
    }

    @ViewBuilder private func content(_ plan: RecipientGroupsPlan) -> some View {
        HStack {
            Text(plan.name).font(ConfettiFont.subheading)
            Spacer()
            Text(plan.date.date.formatted(.dateTime.month(.abbreviated).day().year()))
                .font(ConfettiFont.detail)
        }
        Text(budgets ? "Budgets" : "Recipient groups")
            .font(ConfettiFont.display).accessibilityAddTraits(.isHeader)
        if budgets {
            holiday(plan)
            ForEach(plan.groups) { group in
                envelope(group, tone: tone(group.id, in: plan))
            }
            if !plan.ungrouped.isEmpty {
                ConfettiCard {
                    VStack(alignment: .leading, spacing: 6) {
                        Text("Ungrouped").font(ConfettiFont.subheading)
                        ForEach(plan.ungrouped) { person in budgetPerson(person) }
                    }
                }
            }
        } else {
            if !plan.groups.isEmpty {
                ScrollView(.horizontal) {
                    HStack(spacing: 6) {
                        groupFilter("All groups", id: nil)
                        ForEach(plan.groups) { group in groupFilter(group.name, id: group.id) }
                    }
                }
                .scrollIndicators(.hidden)
                .accessibilityLabel("Filter recipient groups")
            }
            if let kids = plan.groups.first(where: \.isKids), selectedGroupID == nil || selectedGroupID == kids.id {
                kidsCard(kids)
            }
            ForEach(plan.groups.filter { !$0.isKids && (selectedGroupID == nil || selectedGroupID == $0.id) }) { group in
                shortCard(group, tone: tone(group.id, in: plan))
            }
            holiday(plan)
        }
        if plan.groups.isEmpty && (!budgets || plan.ungrouped.isEmpty) {
            Text(budgets ? "No event recipients yet." : "Add a group to organize event recipients.")
                .font(ConfettiFont.detail).foregroundStyle(ConfettiColor.muted)
        }
        if !plan.closed {
            Button("+ New group") { creating = true }
                .buttonStyle(ConfettiButtonStyle(.secondary))
        }
    }

    private func groupFilter(_ name: String, id: String?) -> some View {
        let selected = selectedGroupID == id
        return Button(name) { selectedGroupID = id }
            .buttonStyle(ConfettiButtonStyle(selected ? .primary : .secondary))
            .accessibilityAddTraits(selected ? .isSelected : [])
    }

    private func tone(_ id: String, in plan: RecipientGroupsPlan) -> GroupTone {
        GroupTone.at(plan.groups.firstIndex(where: { $0.id == id }) ?? 5)
    }

    private func holiday(_ plan: RecipientGroupsPlan) -> some View {
        let fills = plan.segments.flatMap { segment -> [GroupMeter.Fill] in
            let color = tone(segment.id, in: plan).ink
            return [.init(amount: segment.spent, color: color), .init(amount: segment.planned, color: color.opacity(0.26))]
        }
        return ConfettiCard(fill: ConfettiColor.christmasDoor) {
            VStack(alignment: .leading, spacing: 6) {
                HStack {
                    Text("\(plan.name) budget").font(ConfettiFont.subheading)
                    Spacer()
                    Text(budgetLabel(plan.total.spent, plan.budgetTotal)).font(ConfettiFont.label)
                }
                GroupMeter(fills: fills, target: plan.budgetTotal)
                Text(plan.total.plannedCount > 0 ? "+ \(money(plan.total.planned)) planned" : "No plans")
                    .font(ConfettiFont.detail)
                Text("Surprises for you stay hidden.").font(ConfettiFont.caption).foregroundStyle(ConfettiColor.muted)
                Button(action: switchBudgetView) {
                    Label(budgets ? "View groups" : "View budgets", systemImage: "arrow.right")
                        .font(ConfettiFont.label).frame(minHeight: 44)
                }
            }
        }
    }

    private func avatar(_ name: String, _ photo: String?) -> some View {
        StickerAvatar(name: name, sticker: StickerImage(dataURI: photo),
                      photoURL: personPhotoURL(photo, model: model), size: 32)
            .accessibilityHidden(true)
    }

    private func personName(_ person: GroupPerson) -> some View {
        HStack(spacing: 6) {
            avatar(person.personName, person.photoUrl)
            Text(person.personName).font(ConfettiFont.label)
        }
    }

    private func kidsCard(_ group: RecipientGroupCard) -> some View {
        let targets = [group.unitCountTarget.map { "\($0) gifts" }, group.unitMoneyTarget.map(money)]
            .compactMap { $0 }.joined(separator: " / ")
        return ConfettiCard {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text(group.name).font(ConfettiFont.heading)
                    Spacer()
                    if !targets.isEmpty { Text("\(targets) each").font(ConfettiFont.detail) }
                }
                ForEach(Array(group.people.enumerated()), id: \.element.id) { index, person in
                    Divider()
                    kidRow(person, tone: GroupTone.at([0, 2, 1, 3, 4, 5][index % 6]))
                }
                if let fairness = group.fairness {
                    Text(fairnessText(fairness)).font(ConfettiFont.label)
                        .padding(8).frame(maxWidth: .infinity, alignment: .leading)
                        .background(ConfettiColor.christmasAccentSoft, in: RoundedRectangle(cornerRadius: 10))
                        .foregroundStyle(ConfettiColor.christmasDoorInk)
                }
            }
        }
    }

    private func fairnessText(_ fairness: GroupFairness) -> String {
        let bought = fairness.count == 1 ? "1 bought gift" : "\(fairness.count) bought gifts"
        let gap = [fairness.count > 0 ? bought : nil, fairness.money > 0 ? money(fairness.money) : nil]
            .compactMap { $0 }.joined(separator: " and ")
        return gap.isEmpty ? "The kids are even on bought gifts and spending."
            : "\(fairness.behind) is \(gap) behind \(fairness.ahead)."
    }

    private func kidRow(_ person: GroupPerson, tone: GroupTone) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            ViewThatFits(in: .horizontal) {
                HStack {
                    personName(person)
                    Spacer()
                    if !person.isOwn { giftThumbs(person.gifts, tone: tone) }
                }
                VStack(alignment: .leading) {
                    personName(person)
                    if !person.isOwn {
                        ScrollView(.horizontal) { giftThumbs(person.gifts, tone: tone) }
                    }
                }
            }
            if !person.isOwn, let progress = person.progress {
                HStack(alignment: .top, spacing: 12) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(person.countTarget.map { "\(progress.bought) / \($0) gifts" } ?? "\(progress.bought) bought")
                            .font(ConfettiFont.label)
                        GroupPips(bought: progress.bought, planned: progress.plannedCount,
                                  target: person.countTarget, tone: tone.ink)
                        Text(progress.plannedCount > 0 ? "+\(progress.plannedCount) planned" : "No plans")
                            .font(ConfettiFont.caption)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    VStack(alignment: .leading, spacing: 3) {
                        Text(budgetLabel(progress.spent, person.moneyTarget)).font(ConfettiFont.label)
                        GroupMeter(progress, target: person.moneyTarget, tone: tone)
                        Text(progress.plannedCount > 0 ? "+ \(money(progress.planned)) planned" : "No plans")
                            .font(ConfettiFont.caption)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .padding(.leading, 38)
                .foregroundStyle(ConfettiColor.ink)
            }
        }
        .padding(.vertical, 2)
    }

    private func giftThumbs(_ gifts: [ClosetGift], tone: GroupTone) -> some View {
        HStack(spacing: 4) {
            ForEach(gifts) { gift in
                GroupGiftThumb(gift: gift, color: tone.paper, model: model)
            }
        }
    }

    private func shortCard(_ group: RecipientGroupCard, tone: GroupTone) -> some View {
        ConfettiCard {
            HStack(alignment: .center, spacing: 8) {
                Image(systemName: group.shape == .perPerson ? "person.2" : group.shape == .sharedPot ? "tray" : "gift")
                    .frame(width: 32, height: 32).foregroundStyle(tone.ink)
                    .background(tone.paper, in: RoundedRectangle(cornerRadius: 10))
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 3) {
                    Text(group.name).font(ConfettiFont.subheading)
                    Text(group.shape.title).font(ConfettiFont.caption).foregroundStyle(ConfettiColor.muted)
                }
                Spacer()
                if let progress = group.progress {
                    VStack(alignment: .trailing, spacing: 3) {
                        if let covered = group.covered, let eligible = group.eligible {
                            Text("\(covered) of \(eligible) bought for")
                            GroupPips(bought: covered, target: eligible, tone: tone.ink)
                        } else {
                            Text(budgetLabel(progress.spent, group.moneyTarget, cap: group.shape == .exchange))
                            GroupMeter(progress, target: group.moneyTarget, tone: tone).frame(width: 82)
                        }
                    }
                    .font(ConfettiFont.label)
                }
            }
        }
    }

    private func envelope(_ group: RecipientGroupCard, tone: GroupTone) -> some View {
        ConfettiCard(fill: tone.paper) {
            DisclosureGroup {
                if group.people.isEmpty {
                    Text("No members yet").font(ConfettiFont.detail)
                }
                ForEach(group.people) { person in
                    Divider()
                    budgetPerson(person)
                }
            } label: {
                VStack(alignment: .leading, spacing: 4) {
                    HStack {
                        Text(group.name).font(ConfettiFont.subheading)
                        Spacer()
                        if let progress = group.progress {
                            Text("\(progress.bought) bought").font(ConfettiFont.label)
                        }
                    }
                    if let progress = group.progress {
                        HStack {
                            Text(budgetLabel(progress.spent, group.moneyTarget, cap: group.shape == .exchange))
                            Spacer()
                            Text(progress.plannedCount > 0 ? "+ \(money(progress.planned)) planned" : "No plans")
                        }
                        .font(ConfettiFont.detail)
                        GroupMeter(progress, target: group.moneyTarget, tone: tone, track: ConfettiColor.surface)
                    }
                }
                .frame(minHeight: 44)
                .contentShape(Rectangle())
                .background {
                    GeometryReader { proxy in
                        Path { path in
                            path.move(to: CGPoint(x: 0, y: proxy.size.height))
                            path.addLine(to: CGPoint(x: proxy.size.width / 2, y: 0))
                            path.addLine(to: CGPoint(x: proxy.size.width, y: proxy.size.height))
                        }
                        .stroke(tone.ink.opacity(0.15), lineWidth: 1)
                    }
                    .allowsHitTesting(false)
                    .accessibilityHidden(true)
                }
            }
            .tint(tone.ink)
        }
    }

    private func budgetPerson(_ person: GroupPerson) -> some View {
        HStack {
            personName(person)
            Spacer()
            if !person.isOwn, let progress = person.progress {
                Text("\(progress.bought) bought · \(budgetLabel(progress.spent, person.moneyTarget))")
                    .font(ConfettiFont.detail).multilineTextAlignment(.trailing)
            }
        }
    }

    private func load() async {
        do {
            plan = try await (budgets ? model.client.recipientBudgets(eventID: eventID)
                                      : model.client.recipientGroups(eventID: eventID))
            error = nil
        } catch is CancellationError {
        } catch {
            self.error = error.localizedDescription
        }
    }
}

private struct GroupGiftThumb: View {
    let gift: ClosetGift
    let color: Color
    let model: AppModel

    var body: some View {
        let fallback = gift.state == .idea ? "lightbulb" : "gift"
        color.frame(width: 30, height: 30)
            .overlay {
                if let url = giftImageURL(gift.imageUrl, model: model) {
                    ConfettiRemoteImage(url: url) { Image(systemName: fallback) }
                } else {
                    Image(systemName: fallback)
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: 8))
            .accessibilityLabel(gift.name)
    }
}

private struct NativeGroupCreator: View {
    let model: AppModel
    let eventID: Int
    let candidates: [GroupCandidate]
    let onCreate: (RecipientGroupsPlan) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var name = ""
    @State private var shape = RecipientGroupShape.perPerson
    @State private var count = ""
    @State private var budget = ""
    @State private var selected = Set<Int>()
    @State private var busy = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            Form {
                Section("Group name") {
                    TextField("Name", text: $name).accessibilityLabel("Group name")
                }
                Section("How do you give?") {
                    ForEach(RecipientGroupShape.allCases) { option in
                        Button {
                            shape = option
                        } label: {
                            Label(option.title, systemImage: shape == option ? "largecircle.fill.circle" : "circle")
                                .frame(minHeight: 44)
                        }
                        .buttonStyle(.plain)
                        .accessibilityAddTraits(shape == option ? .isSelected : [])
                    }
                }
                Section(shape == .perPerson ? "Target per person" : "Group target") {
                    if shape != .sharedPot {
                        TextField("Gift count (optional)", text: $count).keyboardType(.numberPad)
                    }
                    TextField(shape == .exchange ? "Price cap (optional)" : "Budget (optional)", text: $budget)
                        .keyboardType(.decimalPad)
                }
                Section("Who’s in it?") {
                    ForEach(candidates) { person in
                        Toggle(isOn: Binding(
                            get: { selected.contains(person.id) },
                            set: { value in
                                if value { selected.insert(person.id) } else { selected.remove(person.id) }
                            }
                        )) {
                            HStack {
                                StickerAvatar(name: person.name, sticker: StickerImage(dataURI: person.photoUrl),
                                              photoURL: personPhotoURL(person.photoUrl, model: model), size: 30)
                                    .accessibilityHidden(true)
                                Text(person.name)
                            }
                        }
                    }
                }
                if let error { ErrorNotice(message: error) }
                Button(busy ? "Creating group…" : "Create group") {
                    Task { await create() }
                }
                .buttonStyle(ConfettiButtonStyle(.primary))
                .disabled(busy || name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
            .navigationTitle("New group")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() }.disabled(busy) } }
            .interactiveDismissDisabled(busy)
        }
    }

    private func create() async {
        guard !busy else { return }
        let countTarget = shape == .sharedPot ? nil : Int(count)
        let moneyTarget = Decimal(string: budget, locale: .current)
        guard (shape == .sharedPot || count.isEmpty || countTarget.map { (0...2_147_483_647).contains($0) } == true),
              (budget.isEmpty || moneyTarget.map { $0 >= 0 && $0 <= 99_999_999.99 } == true) else {
            error = "Enter a valid gift count and budget."
            return
        }
        busy = true
        defer { busy = false }
        do {
            let input = RecipientGroupInput(name: name.trimmingCharacters(in: .whitespacesAndNewlines), shape: shape,
                                            countTarget: countTarget, moneyTarget: moneyTarget, memberIds: selected.sorted())
            let result = try await model.client.createRecipientGroup(eventID: eventID, input: input)
            onCreate(result)
            dismiss()
        } catch {
            self.error = error.localizedDescription
        }
    }
}
