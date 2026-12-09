import SwiftUI
import FamilyGiftingKit
import UniformTypeIdentifiers

struct EventDragItem: Codable, Transferable {
    enum Kind: String, Codable { case idea, placement }

    let kind: Kind
    let eventID: Int
    let itemID: Int

    static var transferRepresentation: some TransferRepresentation {
        CodableRepresentation(contentType: UTType(exportedAs: "dev.familygifting.app.planning-item"))
            .visibility(.ownProcess)
    }
}

struct NativeEventWorkspace: View {
    enum Section: String, CaseIterable {
        case who = "Who", closet = "Closet", groups = "Groups"
    }

    let model: AppModel
    let eventID: Int
    var event: EventPlan?
    var onPlanUpdate: (EventPlan) -> Void = { _ in }
    @Environment(\.confettiTheme) private var theme
    @State var section: Section
    @State var budgets = false
    @State private var loadedEvent: EventPlan?

    var body: some View {
        VStack(spacing: 0) {
            VStack(spacing: 8) {
                if let event = event ?? loadedEvent { eventBanner(event) }
                HStack(spacing: 4) {
                    ForEach(Section.allCases, id: \.self) { option in
                        Button { section = option } label: {
                            Text(option.rawValue)
                                .font(ConfettiFont.label)
                                .frame(maxWidth: .infinity, minHeight: ConfettiSpacing.touchTarget)
                                .foregroundStyle(section == option ? theme.accent : ConfettiColor.ink)
                                .background(section == option ? theme.accentSoft : .clear,
                                            in: RoundedRectangle(cornerRadius: 11))
                        }
                        .buttonStyle(.plain)
                        .accessibilityAddTraits(section == option ? .isSelected : [])
                    }
                }
                .padding(4)
                .background(ConfettiColor.surface, in: RoundedRectangle(cornerRadius: 15))
                .overlay(RoundedRectangle(cornerRadius: 15).strokeBorder(ConfettiColor.line).allowsHitTesting(false))
                .accessibilityElement(children: .contain)
                .accessibilityLabel("Holiday planning views")
            }
            .padding(.horizontal, 16)
            .frame(maxWidth: 740)
            switch section {
            case .who:
                NativeWhoNeedsGifts(model: model, eventID: eventID, onPlanUpdate: onPlanUpdate)
            case .closet:
                NativePresentCloset(model: model, eventID: eventID)
            case .groups:
                NativeRecipientGroups(model: model, eventID: eventID, budgets: budgets) { budgets.toggle() }
                    .id(budgets)
            }
        }
        .background(theme.paper)
        .navigationTitle("Holiday planning")
        .navigationBarTitleDisplayMode(.inline)
        .task(id: eventID) {
            if event == nil { loadedEvent = try? await model.client.eventPlan(id: eventID) }
        }
    }

    private func eventBanner(_ event: EventPlan) -> some View {
        VStack(spacing: 6) {
            HStack(alignment: .firstTextBaseline) {
                Text(event.name).font(ConfettiFont.subheading)
                Spacer(minLength: 8)
                Text(event.date.date.formatted(.dateTime.month(.abbreviated).day().year()))
                    .font(ConfettiFont.detail).foregroundStyle(ConfettiColor.muted)
            }
            .foregroundStyle(ConfettiColor.ink)
            if model.christmas {
                Canvas { context, size in
                    let stripeWidth: CGFloat = 12
                    let colors = [theme.accent, ConfettiColor.christmasDoor, ConfettiColor.green]
                    for index in 0...Int(size.width / stripeWidth) + 1 {
                        let start = CGFloat(index) * stripeWidth
                        var stripe = Path()
                        stripe.move(to: CGPoint(x: start, y: 0))
                        stripe.addLine(to: CGPoint(x: start + stripeWidth, y: 0))
                        stripe.addLine(to: CGPoint(x: start + stripeWidth - 4, y: size.height))
                        stripe.addLine(to: CGPoint(x: start - 4, y: size.height))
                        stripe.closeSubpath()
                        context.fill(stripe, with: .color(colors[index % colors.count]))
                    }
                }
                .background(theme.accent)
                .frame(height: 5)
                .clipShape(Capsule())
                .accessibilityHidden(true)
            }
        }
    }
}

struct NativeEventsView: View {
    let model: AppModel
    @Environment(\.confettiTheme) private var theme
    @Environment(\.dynamicTypeSize) private var textSize
    @State private var mode = EventCalendarMode.upcoming
    @State private var includeClosed = true
    @State private var firstYear = Calendar(identifier: .gregorian).component(.year, from: .now)
    @State private var selectedDate = Date.now
    @State private var plans: [EventPlan] = []
    @State private var planRevision = 0
    @State private var loading = false
    @State private var loadError: String?
    @State private var showingCreator = false
    @State private var createdPlan: Int?
    @State private var openPlan: Int?

    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 16) {
                ViewThatFits(in: .horizontal) {
                    HStack(alignment: .top, spacing: 12) { introduction; Spacer(minLength: 0); addButton }
                    VStack(alignment: .leading, spacing: 12) { introduction; addButton }
                }
                EventSwitches(selection: $mode)

                if mode != .month { yearFilters }
                if let error = loadError ?? model.error {
                    ErrorNotice(message: error)
                    Button("Try again") { Task { await refresh() } }
                        .buttonStyle(ConfettiButtonStyle(.secondary))
                }
                if loading && plans.isEmpty && model.occasions.isEmpty {
                    ProgressView("Loading events…")
                } else {
                    switch mode {
                    case .upcoming: upcoming
                    case .season: seasons
                    case .month: month
                    }
                }
                if model.hasMore {
                    Button("Load more events") { Task { await model.loadMore() } }
                        .buttonStyle(ConfettiButtonStyle(.secondary))
                        .disabled(model.busy)
                }
            }
            .padding(20)
            .frame(maxWidth: 700)
            .frame(maxWidth: .infinity)
        }
        .foregroundStyle(ConfettiColor.ink)
        .background(theme.paper)
        .task { await loadPlans() }
        .refreshable { await refresh() }
        .navigationDestination(for: EventCalendarEntry.ID.self) { route in
            NativeEventPlanView(model: model, route: route, onUpdate: store)
        }
        .navigationDestination(item: $openPlan) { id in
            NativeEventPlanView(model: model, route: .plan(id), onUpdate: store)
        }
        .sheet(isPresented: $showingCreator, onDismiss: showCreatedPlan) {
            NativeEventCreator(model: model) { event in
                store(event)
                createdPlan = event.id
                showingCreator = false
            }
        }
    }

    private var introduction: some View {
        VStack(alignment: .leading, spacing: 5) {
            Text("Good days ahead.")
                .font(ConfettiFont.display)
                .accessibilityAddTraits(.isHeader)
            Text("Your family calendar, all in one place.")
                .font(ConfettiFont.detail)
                .foregroundStyle(ConfettiColor.muted)
        }
        .fixedSize(horizontal: false, vertical: true)
    }

    private var addButton: some View {
        Button("Add event", systemImage: "plus") { showingCreator = true }
            .buttonStyle(ConfettiButtonStyle(.primary))
    }

    private var entries: [EventCalendarEntry] {
        EventCalendarEntry.timeline(plans: plans, occasions: model.occasions)
    }

    private var yearEntries: [EventCalendarEntry] {
        entries.filter { (firstYear...(firstYear + 1)).contains($0.year) && (includeClosed || !$0.isClosed) }
    }

    private var yearFilters: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 12) { years; closedToggle }
            VStack(alignment: .leading, spacing: 8) { years; closedToggle }
        }
    }

    private var years: some View {
        let currentYear = Calendar(identifier: .gregorian).component(.year, from: .now)
        let recordedYears = entries.map(\.year)
        let startYears = Set(Array((currentYear - 5)...(currentYear + 5)) + recordedYears + recordedYears.map { $0 - 1 })
            .filter { $0 > 0 }
            .sorted(by: >)
        return Menu {
            Picker("Starting year", selection: $firstYear) {
                ForEach(startYears, id: \.self) { year in
                    Text(verbatim: "\(year)–\(year + 1)").tag(year)
                }
            }
        } label: {
            Label("\(firstYear.formatted(.number.grouping(.never)))–\((firstYear + 1).formatted(.number.grouping(.never)))",
                  systemImage: "calendar")
                .font(ConfettiFont.label)
                .frame(minWidth: 44, minHeight: 44)
        }
        .tint(theme.accent)
        .accessibilityLabel("Calendar years")
        .accessibilityValue(Text(verbatim: "\(firstYear) through \(firstYear + 1)"))
    }

    private var closedToggle: some View {
        Toggle("Include closed", isOn: $includeClosed)
            .toggleStyle(.button)
            .buttonStyle(ConfettiButtonStyle(includeClosed ? .secondary : .tertiary))
            .tint(theme.accent)
    }

    private var upcoming: some View {
        let today = CalendarDate(localDate: .now)
        let future = yearEntries.filter { row in
            !row.isClosed && today.map { row.date >= $0 } == true
        }
        let closed = yearEntries.filter(\.isClosed).reversed()
        return VStack(alignment: .leading, spacing: 10) {
            sectionHeading("Next celebrations")
            if future.isEmpty {
                empty("No upcoming events", "Add a birthday, holiday, or day of your own.")
            }
            ForEach(future) { entry in row(entry, countdown: true) }
            if !closed.isEmpty {
                sectionHeading("Closed events").padding(.top, 8)
                ForEach(Array(closed)) { entry in
                    DisclosureGroup {
                        row(entry)
                    } label: {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(entry.name).font(ConfettiFont.label)
                            Text(entry.date.date.formatted(.dateTime.month(.abbreviated).day().year()))
                                .font(ConfettiFont.caption)
                                .foregroundStyle(ConfettiColor.muted)
                        }
                        .frame(minHeight: 44)
                    }
                    .padding(.horizontal, 12)
                    .background(ConfettiColor.subtle, in: RoundedRectangle(cornerRadius: 14))
                    .tint(ConfettiColor.ink)
                }
            }
        }
    }

    private var seasons: some View {
        let rows = yearEntries
        return VStack(alignment: .leading, spacing: 10) {
            sectionHeading("Season by season")
            if rows.isEmpty { empty("No events in these years", "Choose another range or add an event.") }
            ForEach(Array(rows.enumerated()), id: \.element.id) { index, entry in
                if index == 0 || rows[index - 1].season != entry.season || rows[index - 1].year != entry.year {
                    Text("\(entry.season) \(entry.year.formatted(.number.grouping(.never)))")
                        .font(ConfettiFont.label)
                        .foregroundStyle(theme.accent)
                        .accessibilityAddTraits(.isHeader)
                        .padding(.top, 8)
                }
                row(entry)
            }
        }
    }

    private var month: some View {
        let selectedDay = CalendarDate(localDate: selectedDate)
        let chosen = entries.filter { $0.date == selectedDay && (includeClosed || !$0.isClosed) }
        return VStack(alignment: .leading, spacing: 10) {
            ConfettiCard {
                if textSize.isAccessibilitySize {
                    DatePicker("Choose a date", selection: $selectedDate, displayedComponents: .date)
                        .datePickerStyle(.compact)
                        .frame(minHeight: 44)
                } else {
                    DatePicker("Choose a date", selection: $selectedDate, displayedComponents: .date)
                        .datePickerStyle(.graphical)
                }
            }
            .tint(theme.accent)
            closedToggle
            sectionHeading(selectedDate.formatted(.dateTime.weekday(.wide).month(.abbreviated).day()))
            if chosen.isEmpty { empty("No events on this date", "Choose a different date to see its events.") }
            ForEach(chosen) { entry in row(entry) }
        }
    }

    private func sectionHeading(_ title: String) -> some View {
        Text(title).font(ConfettiFont.heading).accessibilityAddTraits(.isHeader)
    }

    private func empty(_ title: String, _ message: String) -> some View {
        ConfettiCard {
            ConfettiEmptyState(title: title, message: message, systemImage: "calendar")
        }
    }

    private func row(_ entry: EventCalendarEntry, countdown: Bool = false) -> some View {
        NavigationLink(value: entry.id) {
            EventAgendaRow(entry: entry, showsCountdown: countdown)
        }
        .buttonStyle(.plain)
    }

    private func refresh() async {
        await model.reload()
        await loadPlans()
    }

    private func loadPlans() async {
        guard !loading else { return }
        loading = true
        loadError = nil
        let revision = planRevision
        defer { loading = false }
        do {
            let fetched = try await model.client.eventPlans()
            if revision == planRevision { plans = fetched }
        } catch {
            loadError = eventError(error, model: model)
        }
    }

    private func store(_ event: EventPlan) {
        planRevision += 1
        plans.removeAll { $0.id == event.id }
        plans.append(event)
    }

    private func showCreatedPlan() {
        openPlan = createdPlan
        createdPlan = nil
    }
}

private enum EventCalendarMode: String, CaseIterable, Hashable {
    case month = "Month"
    case upcoming = "Upcoming"
    case season = "Season"
}

private enum EventKind: String, CaseIterable, Hashable {
    case holiday = "Holiday"
    case birthday = "Birthday"
    case custom = "Custom"
}

struct EventSwitches<Option: RawRepresentable & CaseIterable & Hashable>: View where Option.RawValue == String {
    @Binding var selection: Option
    @Environment(\.dynamicTypeSize) private var textSize

    var body: some View {
        if textSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 6) { options }
        } else {
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 6) { options }
                VStack(alignment: .leading, spacing: 6) { options }
            }
        }
    }

    private var options: some View {
        ForEach(Array(Option.allCases), id: \.self) { option in
            Button(option.rawValue) { selection = option }
                .buttonStyle(ConfettiButtonStyle(selection == option ? .primary : .secondary))
                .accessibilityAddTraits(selection == option ? .isSelected : [])
        }
    }
}

private struct EventAgendaRow: View {
    let entry: EventCalendarEntry
    let showsCountdown: Bool
    @Environment(\.confettiTheme) private var theme
    @Environment(\.dynamicTypeSize) private var textSize

    var body: some View {
        ConfettiCard {
            if textSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 8) {
                    details
                    countdown
                }
            } else {
                HStack(spacing: 12) {
                    dateTile
                    details
                    Spacer(minLength: 0)
                    countdown
                }
            }
        }
        .accessibilityElement(children: .combine)
    }

    private var dateTile: some View {
        VStack(spacing: 0) {
            Text(entry.date.date.formatted(.dateTime.month(.abbreviated))).font(ConfettiFont.caption).textCase(.uppercase)
            Text(entry.date.date.formatted(.dateTime.day())).font(ConfettiFont.heading)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 7)
        .frame(minWidth: 48)
        .background(theme.birthdayFill, in: RoundedRectangle(cornerRadius: 12))
        .accessibilityHidden(true)
    }

    private var details: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(entry.name).font(ConfettiFont.subheading)
            Text(entry.date.date.formatted(.dateTime.month(.abbreviated).day().year()))
                .font(ConfettiFont.caption)
                .foregroundStyle(ConfettiColor.muted)
            if let plan = entry.plan {
                Text("\(plan.purchasedCount) of \(plan.giftCount) gifts bought")
                    .font(ConfettiFont.caption)
                    .foregroundStyle(ConfettiColor.muted)
                if let budget = plan.budgetTotal {
                    Text("Budget \(money(budget))")
                        .font(ConfettiFont.caption)
                        .foregroundStyle(ConfettiColor.muted)
                }
            }
            if entry.isClosed { ConfettiStatusPill(title: "Closed", tone: .idea) }
        }
        .fixedSize(horizontal: false, vertical: true)
    }

    @ViewBuilder private var countdown: some View {
        if showsCountdown,
           let days = Calendar.current.dateComponents([.day], from: Calendar.current.startOfDay(for: .now), to: entry.date.date).day {
            Text(days == 0 ? "Today" : "\(days)d")
                .font(ConfettiFont.label)
                .foregroundStyle(theme.accent)
                .accessibilityLabel(days == 0 ? "Today" : "\(days) days away")
        }
    }
}

struct NativeEventCreator: View {
    let model: AppModel
    let onCreated: (EventPlan) -> Void
    @Environment(\.dismiss) private var dismiss
    @Environment(\.confettiTheme) private var theme
    @State private var kind = EventKind.holiday
    @State private var search = ""
    @State private var path: [HolidayRoute] = []
    @State private var saving = false

    var body: some View {
        NavigationStack(path: $path) {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    Text(kind == .holiday ? "Pick a holiday" : "Plan an event")
                        .font(ConfettiFont.display)
                        .accessibilityAddTraits(.isHeader)
                    if kind == .holiday {
                        Text("Start a little family tradition.")
                            .font(ConfettiFont.detail)
                            .foregroundStyle(ConfettiColor.muted)
                    }
                    EventSwitches(selection: $kind)
                    switch kind {
                    case .holiday:
                        holidayList
                    case .birthday, .custom:
                        EventDraftFields(model: model, kind: kind, saving: $saving, onCreated: onCreated)
                            .id(kind)
                    }
                }
                .padding(20)
                .frame(maxWidth: 640)
                .frame(maxWidth: .infinity)
            }
            .scrollDismissesKeyboard(.interactively)
            .background(theme.paper)
            .foregroundStyle(ConfettiColor.ink)
            .navigationTitle("New event")
            .navigationBarTitleDisplayMode(.inline)
            .disabled(saving)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }.frame(minHeight: 44).disabled(saving)
                }
            }
            .navigationDestination(for: HolidayRoute.self) { route in
                switch route {
                case .pick(let id):
                    if let holiday = model.holidays.first(where: { $0.id == id }) {
                        ScrollView {
                            EventDraftFields(model: model, kind: .holiday, holiday: holiday, saving: $saving, onCreated: onCreated)
                                .padding(20)
                                .frame(maxWidth: 640)
                                .frame(maxWidth: .infinity)
                        }
                        .scrollDismissesKeyboard(.interactively)
                        .foregroundStyle(ConfettiColor.ink)
                        .background(theme.paper)
                        .navigationTitle(holiday.name)
                    }
                case .create:
                    CreateHolidayView(model: model, saving: $saving) { holiday in
                        model.holidays.removeAll { $0.id == holiday.id }
                        model.holidays.append(holiday)
                        path = [.pick(holiday.id)]
                    }
                }
            }
        }
        .interactiveDismissDisabled(saving)
        .tint(theme.accent)
    }

    private var holidayList: some View {
        let holidays = Holiday.upcoming(model.holidays, matching: search)
        return VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 10) {
                Image(systemName: "magnifyingglass").accessibilityHidden(true)
                TextField("Find a holiday", text: $search)
                    .textInputAutocapitalization(.never)
                    .frame(minHeight: 44)
            }
            .font(ConfettiFont.body)
            .padding(.horizontal, 12)
            .background(.white, in: RoundedRectangle(cornerRadius: 13))
            .overlay { RoundedRectangle(cornerRadius: 13).strokeBorder(ConfettiColor.line) }

            Text("Coming up next").font(ConfettiFont.subheading).accessibilityAddTraits(.isHeader)
            if let error = model.error {
                ErrorNotice(message: error)
                Button("Try again") { Task { await model.reload() } }
                    .buttonStyle(ConfettiButtonStyle(.secondary))
            }
            if model.busy && model.holidays.isEmpty {
                ProgressView("Loading holidays…")
            } else if holidays.isEmpty {
                Text(search.isEmpty ? "No holidays in the catalog yet." : "No holidays match your search.")
                    .font(ConfettiFont.detail)
                    .foregroundStyle(ConfettiColor.muted)
            }
            ForEach(holidays) { holiday in
                NavigationLink(value: HolidayRoute.pick(holiday.id)) {
                    HolidayPickerRow(holiday: holiday)
                }
                .buttonStyle(.plain)
                Divider()
            }
            Button("Add a holiday of your own", systemImage: "plus") { path.append(.create) }
                .buttonStyle(ConfettiButtonStyle(.secondary, expands: true))
        }
    }

    private enum HolidayRoute: Hashable {
        case pick(Int)
        case create
    }
}

private struct HolidayPickerRow: View {
    let holiday: Holiday
    @Environment(\.confettiTheme) private var theme
    @Environment(\.dynamicTypeSize) private var textSize

    var body: some View {
        HStack(spacing: 12) {
            if !textSize.isAccessibilitySize {
                Image(systemName: holiday.key == "christmas" ? "tree" : "calendar")
                    .frame(width: 36, height: 36)
                    .foregroundStyle(ConfettiColor.ink)
                    .background(theme.birthdayFill, in: RoundedRectangle(cornerRadius: 12))
                    .accessibilityHidden(true)
            }
            VStack(alignment: .leading, spacing: 4) {
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 6) { name; major }
                    VStack(alignment: .leading, spacing: 4) { name; major }
                }
                Text(holiday.nextDate.date.formatted(.dateTime.weekday(.abbreviated).month(.abbreviated).day().year()))
                    .font(ConfettiFont.caption)
                    .foregroundStyle(ConfettiColor.muted)
                if holiday.daysUntil >= 0 {
                    Text(holiday.daysUntil == 0 ? "Today" : "In \(holiday.daysUntil) days")
                        .font(ConfettiFont.caption)
                        .foregroundStyle(ConfettiColor.muted)
                }
            }
            .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
            Image(systemName: "plus").foregroundStyle(theme.accent).accessibilityHidden(true)
        }
        .frame(minHeight: 48)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
    }

    private var name: some View { Text(holiday.name).font(ConfettiFont.subheading) }

    @ViewBuilder private var major: some View {
        if holiday.isMajor {
            Text("★ Major")
                .font(ConfettiFont.caption)
                .padding(.horizontal, 6)
                .padding(.vertical, 2)
                .background(theme.birthdayFill, in: RoundedRectangle(cornerRadius: 6))
                .accessibilityLabel("Major holiday")
        }
    }
}

private struct EventDraftFields: View {
    let model: AppModel
    let kind: EventKind
    let holiday: Holiday?
    let onCreated: (EventPlan) -> Void
    @State private var name: String
    @State private var date: Date
    @State private var budget = ""
    @Binding var saving: Bool
    @State private var error: String?
    @State private var partialOccasion: Occasion?

    init(model: AppModel, kind: EventKind, holiday: Holiday? = nil, saving: Binding<Bool>,
         onCreated: @escaping (EventPlan) -> Void) {
        self.model = model
        self.kind = kind
        self.holiday = holiday
        self.onCreated = onCreated
        _saving = saving
        _name = State(initialValue: holiday?.name ?? "")
        _date = State(initialValue: holiday?.nextDate.date ?? .now)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            if let holiday { HolidayPickerRow(holiday: holiday).accessibilityHidden(true) }
            ConfettiCard {
                VStack(alignment: .leading, spacing: 14) {
                    TextField("Event name", text: $name)
                        .textContentType(.none)
                        .font(ConfettiFont.body)
                        .frame(minHeight: 44)
                    Divider()
                    EventDateField(title: "Event date", date: $date)
                    Divider()
                    TextField("Budget (optional)", text: $budget)
                        .keyboardType(.decimalPad)
                        .font(ConfettiFont.body)
                        .frame(minHeight: 44)
                }
            }
            if let error { ErrorNotice(message: error) }
            if saving { ProgressView("Saving your event…") }
            let canPlanForEveryone = kind == .holiday && !model.people.isEmpty
            if canPlanForEveryone {
                Button("Plan for everyone", systemImage: "person.3") { Task { await save(forEveryone: true) } }
                    .buttonStyle(ConfettiButtonStyle(.primary, expands: true))
                    .disabled(saving || cleanName.isEmpty || cleanName.count > 255)
            }
            Button("Create event") { Task { await save() } }
                .buttonStyle(ConfettiButtonStyle(canPlanForEveryone ? .secondary : .primary, expands: true))
                .disabled(saving || cleanName.isEmpty || cleanName.count > 255)
        }
        .disabled(saving)
        .navigationBarBackButtonHidden(saving)
    }

    private var cleanName: String { name.trimmingCharacters(in: .whitespacesAndNewlines) }

    private func save(forEveryone: Bool = false) async {
        guard !saving, let calendarDate = CalendarDate(localDate: date) else { return }
        saving = true
        error = nil
        defer { saving = false }
        do {
            let budgetTotal = try parseEventBudget(budget)
            let type: OccasionType = switch kind {
            case .holiday: .holiday
            case .birthday: .recurring
            case .custom: .other
            }
            let input = EventOccasionCreate(name: cleanName, type: type, date: calendarDate,
                                            holidayId: holiday?.id, birthday: kind == .birthday)
            let occasion = try await resolveOccasion(for: input)
            partialOccasion = occasion
            var event = try await resolvePlan(client: model.client, occasionId: occasion.id,
                                              date: calendarDate, budget: budgetTotal)
            if forEveryone {
                for person in try await eventPlanningCandidates(model.client, event: event) {
                    event = try await model.client.startPlanning(eventID: event.id, personID: person.id)
                }
            }
            await model.reload()
            if holiday?.themeKey != nil {
                do { model.christmas = try await model.client.activeTheme().themeKey == "christmas" }
                catch { model.handle(error) }
            }
            if model.signedIn { onCreated(event) }
        } catch {
            self.error = eventError(error, model: model)
        }
    }

    private func resolveOccasion(for input: EventOccasionCreate) async throws -> Occasion {
        func matches(_ occasion: Occasion) -> Bool {
            occasion.isActive && occasion.type == input.type && occasion.date == input.date &&
                occasion.holidayId == input.holidayId && occasion.subtype == input.subtype &&
                (occasion.holidayId != nil || occasion.name == input.name)
        }
        if let partialOccasion, matches(partialOccasion) { return partialOccasion }
        if let local = model.occasions.first(where: matches) { return local }
        var cursor: Int?
        repeat {
            let page = try await model.client.occasions(cursor: cursor, limit: 100)
            if let existing = page.items.first(where: matches) { return existing }
            cursor = page.nextCursor
        } while cursor != nil
        return try await model.client.createEventOccasion(input)
    }
}

private struct CreateHolidayView: View {
    let model: AppModel
    @Binding var saving: Bool
    let onCreated: (Holiday) -> Void
    @Environment(\.confettiTheme) private var theme
    @State private var name = ""
    @State private var date = Date.now
    @State private var major = false
    @State private var error: String?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                ConfettiCard {
                    VStack(alignment: .leading, spacing: 14) {
                        TextField("Holiday name", text: $name)
                            .font(ConfettiFont.body)
                            .frame(minHeight: 44)
                        Divider()
                        EventDateField(title: "Holiday date", date: $date)
                        Divider()
                        Toggle("Major holiday", isOn: $major).frame(minHeight: 44)
                    }
                }
                if let error { ErrorNotice(message: error) }
                if saving { ProgressView("Saving the holiday…") }
                Button("Save holiday") { Task { await save() } }
                    .buttonStyle(ConfettiButtonStyle(.primary, expands: true))
                    .disabled(saving || cleanName.isEmpty || cleanName.count > 255)
            }
            .padding(20)
            .frame(maxWidth: 640)
            .frame(maxWidth: .infinity)
        }
        .disabled(saving)
        .navigationBarBackButtonHidden(saving)
        .navigationTitle("New holiday")
        .foregroundStyle(ConfettiColor.ink)
        .background(theme.paper)
    }

    private var cleanName: String { name.trimmingCharacters(in: .whitespacesAndNewlines) }

    private func save() async {
        guard !saving else { return }
        let dateParts = Calendar(identifier: .gregorian).dateComponents([.month, .day], from: date)
        guard let month = dateParts.month, let day = dateParts.day else { return }
        let latin = cleanName.applyingTransform(.toLatin, reverse: false) ?? cleanName
        let normalized = latin.folding(options: .diacriticInsensitive, locale: Locale(identifier: "en_US_POSIX")).lowercased()
        let words = normalized.split { !$0.isASCII || !($0.isLetter || $0.isNumber) }
        let key = String(words.joined(separator: "-").prefix(100)).trimmingCharacters(in: CharacterSet(charactersIn: "-"))
        guard !key.isEmpty else {
            error = "Enter a holiday name that contains letters or numbers."
            return
        }
        saving = true
        error = nil
        defer { saving = false }
        do {
            let holiday = try await model.client.createHoliday(HolidayCreate(name: cleanName, key: key, month: month, day: day, isMajor: major))
            onCreated(holiday)
        } catch {
            self.error = eventError(error, model: model)
        }
    }
}

private struct EventDateField: View {
    let title: String
    @Binding var date: Date

    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack { Text(title); Spacer(); picker }
            VStack(alignment: .leading, spacing: 6) { Text(title); picker }
        }
        .font(ConfettiFont.body)
        .accessibilityElement(children: .contain)
    }

    private var picker: some View {
        DatePicker(title, selection: $date, displayedComponents: .date)
            .datePickerStyle(.compact)
            .labelsHidden()
            .frame(minWidth: 44, minHeight: 44)
            .accessibilityLabel(title)
    }
}

struct NativeEventPlanView: View {
    let model: AppModel
    let route: EventCalendarEntry.ID
    var onUpdate: (EventPlan) -> Void = { _ in }
    @Environment(\.confettiTheme) private var theme
    @State private var plan: EventPlan?
    @State private var occasion: Occasion?
    @State private var legacyBudget: BudgetMeter?
    @State private var error: String?
    @State private var busy = false
    @State private var showCloseConfirmation = false
    @State private var showingRecipients = false
    @State private var hoveredPhase: EventPlanPhase?
    @State private var addingGift: EventGiftTarget?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                if let error {
                    ErrorNotice(message: error)
                    Button("Try again") { Task { await load() } }
                        .buttonStyle(ConfettiButtonStyle(.secondary))
                }
                if let plan {
                    planContent(plan)
                } else if let occasion, case .occasion(_, let date) = route {
                    legacyContent(occasion, date: date)
                } else if error == nil {
                    ProgressView("Loading the event plan…")
                }
            }
            .padding(20)
            .frame(maxWidth: 700)
            .frame(maxWidth: .infinity)
        }
        .foregroundStyle(ConfettiColor.ink)
        .background(theme.paper)
        .safeAreaInset(edge: .bottom, spacing: 0) {
            if let plan, !plan.closed, !model.fixture,
               plan.envelopes.contains(where: { $0.gifts.contains { $0.placementId != nil } }) {
                phaseDropTargets(plan)
            }
        }
        .navigationTitle("Event plan")
        .navigationBarTitleDisplayMode(.inline)
        .task(id: route) { await load() }
        .refreshable { await load() }
        .sheet(isPresented: $showingRecipients) {
            if let plan {
                NativeEventRecipients(model: model, eventID: plan.id, onUpdate: store)
            }
        }
        .sheet(item: $addingGift) { target in
            AddEventGiftSheet(model: model, target: target) { Task { await load() } }
        }
    }

    @ViewBuilder private func planContent(_ event: EventPlan) -> some View {
        heading(event.name, date: event.date, closed: event.closed)
        NavigationLink {
            NativeEventWorkspace(model: model, eventID: event.id, event: event, onPlanUpdate: store, section: .who)
        } label: {
            Label("Who needs gifts?", systemImage: "checklist")
        }
        .buttonStyle(ConfettiButtonStyle(.primary))
        NavigationLink {
            NativeEventWorkspace(model: model, eventID: event.id, event: event, onPlanUpdate: store, section: .closet)
        } label: {
            Label("Present Closet", systemImage: "gift")
        }
        .buttonStyle(ConfettiButtonStyle(.primary))
        NavigationLink {
            NativeEventWorkspace(model: model, eventID: event.id, event: event, onPlanUpdate: store, section: .groups)
        } label: {
            Label("Recipient groups", systemImage: "person.3")
        }
        .buttonStyle(ConfettiButtonStyle(.secondary))
        NavigationLink {
            NativeEventWorkspace(model: model, eventID: event.id, event: event, onPlanUpdate: store, section: .groups, budgets: true)
        } label: {
            Label("Budgets", systemImage: "envelope")
        }
        .buttonStyle(ConfettiButtonStyle(.secondary))
        ConfettiCard(fill: ConfettiColor.lavender) {
            VStack(alignment: .leading, spacing: 8) {
                Text("Budget").font(ConfettiFont.heading).accessibilityAddTraits(.isHeader)
                if let limit = event.budgetTotal {
                    Text("\(money(event.spent)) spent of \(money(limit))").font(ConfettiFont.body)
                } else {
                    Text("\(money(event.spent)) spent").font(ConfettiFont.body)
                    Text("No budget set").font(ConfettiFont.detail)
                }
                Text("\(money(event.planned)) planned").font(ConfettiFont.detail)
                if let excess = event.allowanceOverBudget, let limit = event.budgetTotal {
                    Label("Allowances are \(money(excess)) over the \(money(limit)) budget", systemImage: "exclamationmark.triangle")
                        .font(ConfettiFont.body)
                }
                if event.unknownPrices > 0 {
                    Text("Prices missing for \(event.unknownPrices) gifts").font(ConfettiFont.detail)
                }
            }
        }
        Text("Recipients & gifts").font(ConfettiFont.heading).accessibilityAddTraits(.isHeader)
        if !event.closed {
            Button("Add recipients", systemImage: "person.badge.plus") { showingRecipients = true }
                .buttonStyle(ConfettiButtonStyle(.secondary))
                .disabled(busy)
        }
        if event.envelopes.isEmpty {
            ConfettiCard {
                ConfettiEmptyState(title: "No recipients yet", message: "Recipients and their gifts will appear here.", systemImage: "gift")
            }
        }
        ForEach(event.envelopes) { envelope in recipient(envelope, event: event) }
        let gifts = event.giftsNotGiven ?? 0
        let people = event.peopleWithoutBoughtGifts ?? 0
        Button(event.closed ? "Reopen event" : "Close event") {
            if !event.closed && (gifts > 0 || people > 0) {
                showCloseConfirmation = true
            } else {
                Task { await toggleClosed(event) }
            }
        }
        .buttonStyle(ConfettiButtonStyle(.secondary))
        .disabled(busy)
        .alert("Close this event?", isPresented: $showCloseConfirmation) {
            Button("Cancel", role: .cancel) {}
            Button("Close event") { Task { await toggleClosed(event) } }
        } message: {
            Text("\(gifts) \(gifts == 1 ? "gift" : "gifts") not given yet, \(people) \(people == 1 ? "person" : "people") with nothing bought.")
        }
    }

    @ViewBuilder private func legacyContent(_ event: Occasion, date: CalendarDate) -> some View {
        heading(event.name, date: date, closed: !event.isActive)
        if let description = event.description, !description.isEmpty {
            Text(description).font(ConfettiFont.body)
        }
        if let budget = legacyBudget, let limit = budget.budgetTotal {
            ConfettiCard(fill: ConfettiColor.lavender) {
                VStack(alignment: .leading, spacing: 6) {
                    Text("Budget").font(ConfettiFont.heading).accessibilityAddTraits(.isHeader)
                    Text("\(money(budget.purchasedAmount)) spent of \(money(limit))").font(ConfettiFont.body)
                }
            }
        }
        let people = model.people.filter { event.personIds.contains($0.id) }
        if !people.isEmpty {
            Text("Recipients").font(ConfettiFont.heading).accessibilityAddTraits(.isHeader)
            ForEach(people) { person in
                Text(person.displayName).font(ConfettiFont.body)
            }
        }
        if event.isActive {
            if event.type == .holiday && !model.people.isEmpty {
                Button("Plan for everyone", systemImage: "person.3") {
                    Task { await createPlan(for: event.id, date: date, forEveryone: true) }
                }
                .buttonStyle(ConfettiButtonStyle(.primary, expands: true))
                .disabled(busy)
                Text("Starts this holiday’s Event plan with a one-gift target for each recipient.")
                    .font(ConfettiFont.detail).foregroundStyle(ConfettiColor.muted)
            }
            Button("Start a plan") { Task { await createPlan(for: event.id, date: date) } }
                .buttonStyle(ConfettiButtonStyle(model.people.isEmpty ? .primary : .secondary))
                .disabled(busy)
            if event.type == .holiday && !model.people.isEmpty {
                Text("Or start an empty plan and add recipients yourself.")
                    .font(ConfettiFont.detail).foregroundStyle(ConfettiColor.muted)
            }
        }
    }

    private func heading(_ title: String, date: CalendarDate, closed: Bool) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title).font(ConfettiFont.display).accessibilityAddTraits(.isHeader)
            Text(date.date.formatted(.dateTime.weekday(.wide).month(.wide).day().year()))
                .font(ConfettiFont.body).foregroundStyle(ConfettiColor.muted)
            if closed { ConfettiStatusPill(title: "Closed", tone: .idea) }
        }
    }

    private func recipient(_ envelope: EventEnvelope, event: EventPlan) -> some View {
        ConfettiCard {
            VStack(alignment: .leading, spacing: 8) {
                Text(envelope.personName).font(ConfettiFont.subheading).accessibilityAddTraits(.isHeader)
                if envelope.isOwn == true {
                    Text("Surprises for you stay hidden.").font(ConfettiFont.detail).foregroundStyle(ConfettiColor.muted)
                } else {
                    if let allowance = envelope.moneyAllowance {
                        Text("Allowance \(money(allowance))").font(ConfettiFont.detail)
                    }
                    if let limit = envelope.countAllowance {
                        Text("Gift limit \(limit)").font(ConfettiFont.detail)
                    }
                    if envelope.gifts.isEmpty {
                        let saved = model.gifts.ideas(for: envelope.personId, notIn: event.id).count
                        Text(saved == 0 ? "No gifts planned"
                             : "No gifts planned · \(saved) \(saved == 1 ? "idea" : "ideas") saved")
                            .font(ConfettiFont.detail).foregroundStyle(ConfettiColor.muted)
                    }
                    ForEach(Array(envelope.gifts.enumerated()), id: \.offset) { _, gift in
                        Divider()
                        if let placement = gift.placementId, !event.closed, !model.fixture {
                            Label(gift.quantity > 1 ? "\(gift.name) × \(gift.quantity)" : gift.name,
                                  systemImage: "line.3.horizontal")
                                .font(ConfettiFont.body)
                                .frame(minHeight: ConfettiSpacing.touchTarget)
                                .draggable(EventDragItem(kind: .placement, eventID: event.id, itemID: placement))
                            Menu {
                                ForEach(EventPlanPhase.allCases, id: \.self) { phase in
                                    Button {
                                        Task { await changePhase(placement, to: phase, eventID: event.id) }
                                    } label: {
                                        if phase == gift.phase { Label(phase.title, systemImage: "checkmark") }
                                        else { Text(phase.title) }
                                    }
                                }
                            } label: {
                                ConfettiStatusPill(title: gift.phase.title, tone: phaseTone(gift.phase))
                                    .frame(minHeight: 44)
                            }
                            .accessibilityLabel("Phase for \(gift.name)")
                            .accessibilityValue(gift.phase.title)
                            .disabled(busy)
                        } else {
                            Text(gift.quantity > 1 ? "\(gift.name) × \(gift.quantity)" : gift.name).font(ConfettiFont.body)
                            ConfettiStatusPill(title: gift.phase.title, tone: phaseTone(gift.phase))
                        }
                        if let price = gift.price { Text(money(price)).font(ConfettiFont.detail) }
                    }
                    if !event.closed && !model.fixture {
                        Divider()
                        AddEventGiftButton(target: EventGiftTarget(
                            eventID: event.id, eventName: event.name,
                            personID: envelope.personId, personName: envelope.personName
                        )) { addingGift = $0 }
                    }
                }
            }
        }
    }

    private func phaseDropTargets(_ event: EventPlan) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("Drop a gift to move it").font(ConfettiFont.caption)
            ScrollView(.horizontal) {
                HStack(spacing: 6) {
                    ForEach(EventPlanPhase.allCases, id: \.self) { phase in
                        Text(phase.title)
                            .font(ConfettiFont.caption)
                            .padding(.horizontal, 8)
                            .frame(minHeight: ConfettiSpacing.touchTarget)
                            .background(hoveredPhase == phase ? theme.accentSoft : ConfettiColor.subtle,
                                        in: RoundedRectangle(cornerRadius: 10))
                            .dropDestination(for: EventDragItem.self) { items, _ in
                                guard !busy, items.count == 1, let item = items.first,
                                      item.kind == .placement, item.eventID == event.id,
                                      event.envelopes.contains(where: { envelope in
                                          envelope.isOwn != true && envelope.gifts.contains {
                                              $0.placementId == item.itemID && $0.phase != phase
                                          }
                                      }) else { return false }
                                Task { await changePhase(item.itemID, to: phase, eventID: event.id) }
                                return true
                            } isTargeted: { targeted in
                                if targeted { hoveredPhase = phase }
                                else if hoveredPhase == phase { hoveredPhase = nil }
                            }
                            .accessibilityHidden(true)
                    }
                }
            }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 6)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(theme.paper)
    }

    private func phaseTone(_ phase: EventPlanPhase) -> ConfettiStatusTone {
        switch phase {
        case .bought: .purchased
        case .inHand, .wrapped, .given: .received
        case .considering: .idea
        }
    }

    private func load() async {
        guard !busy else { return }
        busy = true
        error = nil
        defer { busy = false }
        do {
            switch route {
            case .plan(let id):
                let event = try await model.client.eventPlan(id: id)
                plan = event
                onUpdate(event)
            case .occasion(let id, let date):
                occasion = try await model.client.occasion(id: id)
                let plans = try await model.client.eventPlans()
                if let event = plans.first(where: { $0.occasionId == id && $0.date == date }) {
                    plan = event
                    onUpdate(event)
                } else {
                    legacyBudget = try await model.client.budget(occasionId: id)
                }
            }
        } catch { self.error = eventError(error, model: model) }
    }

    private func store(_ event: EventPlan) {
        plan = event
        onUpdate(event)
    }

    private func createPlan(for id: Int, date: CalendarDate, forEveryone: Bool = false) async {
        guard !busy else { return }
        busy = true
        error = nil
        defer { busy = false }
        do {
            let event = try await resolvePlan(client: model.client, occasionId: id, date: date,
                                              budget: legacyBudget?.budgetTotal)
            store(event)
            if forEveryone {
                let people = try await eventPlanningCandidates(model.client, event: event)
                for person in people {
                    let updated = try await model.client.startPlanning(eventID: event.id, personID: person.id)
                    store(updated)
                }
            }
        } catch { self.error = eventError(error, model: model) }
    }

    private func changePhase(_ placement: Int, to phase: EventPlanPhase, eventID: Int) async {
        guard !busy else { return }
        busy = true
        hoveredPhase = nil
        error = nil
        defer { busy = false }
        do {
            try await model.client.setEventGiftPhase(id: placement, phase: phase)
            let event = try await model.client.eventPlan(id: eventID)
            plan = event
            onUpdate(event)
            await model.reload()
        } catch { self.error = eventError(error, model: model) }
    }

    private func toggleClosed(_ event: EventPlan) async {
        guard !busy else { return }
        busy = true
        error = nil
        defer { busy = false }
        do {
            let updated = try await model.client.setEventPlanClosed(id: event.id, closed: !event.closed)
            plan = updated
            onUpdate(updated)
        } catch { self.error = eventError(error, model: model) }
    }
}

@MainActor private func eventPlanningCandidates(_ client: APIClient, event: EventPlan) async throws -> [GroupCandidate] {
    async let groups = client.recipientGroups(eventID: event.id)
    async let roll = client.giftRollCall(eventID: event.id)
    return try await event.peopleToPlanFor(groups.candidates, rollCall: roll)
}

struct NativeEventRecipients: View {
    let model: AppModel
    let eventID: Int
    var onUpdate: (EventPlan) -> Void = { _ in }
    @Environment(\.dismiss) private var dismiss
    @Environment(\.confettiTheme) private var theme
    @State private var people: [GroupCandidate]?
    @State private var busy = false
    @State private var error: String?
    @State private var creatingPerson = false
    @State private var closed = false

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    Text("Choose who to include. Each new recipient starts with a one-gift target.")
                        .font(ConfettiFont.detail)
                    if let error {
                        ErrorNotice(message: error)
                        if people == nil {
                            Button("Try again") { Task { await load() } }
                                .buttonStyle(ConfettiButtonStyle(.secondary))
                        }
                    }
                    if let people {
                        if people.isEmpty {
                            Text(closed ? "Reopen the Event plan to add recipients." : "No more people to add.")
                                .font(ConfettiFont.body)
                        } else {
                            Button("Add everyone") { Task { await add(people) } }
                                .buttonStyle(ConfettiButtonStyle(.primary, expands: true))
                            ForEach(people) { person in
                                Button { Task { await add([person]) } } label: {
                                    HStack {
                                        Text(person.name)
                                        Spacer()
                                        Image(systemName: "plus.circle")
                                    }
                                    .frame(minHeight: ConfettiSpacing.touchTarget)
                                    .contentShape(Rectangle())
                                }
                                .accessibilityLabel("Add \(person.name)")
                            }
                        }
                        if !closed {
                            Button("Create a person", systemImage: "person.crop.circle.badge.plus") { creatingPerson = true }
                                .buttonStyle(ConfettiButtonStyle(.secondary))
                        }
                    } else if error == nil {
                        ProgressView("Loading people…")
                    }
                }
                .disabled(busy)
                .padding(20)
                .frame(maxWidth: 700)
                .frame(maxWidth: .infinity, alignment: .top)
            }
            .foregroundStyle(ConfettiColor.ink)
            .background(theme.paper)
            .navigationTitle("Event plan recipients")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() }.disabled(busy) }
            }
        }
        .interactiveDismissDisabled(busy)
        .task { await load() }
        .sheet(isPresented: $creatingPerson, onDismiss: { Task { await load() } }) {
            PersonCreatorView(model: model) { _ in }
        }
    }

    private func load() async {
        error = nil
        do {
            let event = try await model.client.eventPlan(id: eventID)
            closed = event.closed
            people = try await eventPlanningCandidates(model.client, event: event)
        } catch { self.error = eventError(error, model: model) }
    }

    private func add(_ selection: [GroupCandidate]) async {
        guard !busy else { return }
        busy = true
        error = nil
        defer { busy = false }
        do {
            for person in selection {
                let plan = try await model.client.startPlanning(eventID: eventID, personID: person.id)
                people?.removeAll { $0.id == person.id }
                onUpdate(plan)
            }
            dismiss()
        } catch { self.error = eventError(error, model: model) }
    }
}

private func resolvePlan(client: APIClient, occasionId: Int, date: CalendarDate, budget: Decimal?) async throws -> EventPlan {
    do {
        return try await client.createEventPlan(occasionId: occasionId, date: date, budgetTotal: budget)
    } catch let conflict as APIError {
        guard case .server(statusCode: 409, detail: _) = conflict,
              let existing = try await client.eventPlans().first(where: { $0.occasionId == occasionId && $0.date == date })
        else { throw conflict }
        return existing
    }
}

@MainActor func eventError(_ error: Error, model: AppModel) -> String? {
    if error is CancellationError { return nil }
    if let apiError = error as? APIError {
        if apiError == .sessionChanged { return nil }
        if apiError.isUnauthorized {
            model.handle(error)
            return nil
        }
    }
    return error.localizedDescription
}

private func parseEventBudget(_ text: String) throws -> Decimal? {
    let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else { return nil }
    let separator = Locale.current.decimalSeparator ?? "."
    let parts = trimmed.components(separatedBy: separator)
    guard parts.count <= 2, parts.last?.count ?? 0 <= (parts.count == 2 ? 2 : 8),
          parts.allSatisfy({ $0.allSatisfy(\.isNumber) }),
          let value = Decimal(string: trimmed, locale: .current),
          value >= 0, value < 100_000_000 else {
        throw EventBudgetError.invalidAmount
    }
    return value
}

private enum EventBudgetError: LocalizedError {
    case invalidAmount

    var errorDescription: String? { "Enter a budget below 100 million with up to two decimal places." }
}
