import FamilyGiftingKit
import SwiftUI

struct GiftCatalogPicker: View {
    let model: AppModel
    let kind: CatalogKind
    let selected: [CatalogEntry]
    var suggested: CatalogEntry?
    let onSelect: (CatalogEntry) -> Void
    var onClear: (() -> Void)?
    @Binding var busy: Bool

    @Environment(\.confettiTheme) private var theme
    @Environment(\.dynamicTypeSize) private var dynamicType
    @State private var directory: [CatalogEntry] = []
    @State private var recents: [CatalogEntry] = []
    @State private var more = false
    @State private var text = ""
    @State private var error: String?
    @State private var loading = true

    private var columns: [GridItem] {
        Array(repeating: GridItem(.flexible(minimum: 0), spacing: 8), count: dynamicType.isAccessibilitySize ? 2 : 3)
    }

    private var alphabetic: [CatalogEntry] {
        var entries: [Int: CatalogEntry] = [:]
        for entry in selected + recents + directory { entries[entry.id] = entry }
        return entries.values.sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
    }

    private var featured: [CatalogEntry] {
        let starters = kind.starterNames.compactMap { name in alphabetic.first { $0.name == name } }
        var ids = Set<Int>()
        let ordered = [suggested].compactMap { $0 } + recents + starters + alphabetic
        return Array(ordered.filter { ids.insert($0.id).inserted }.prefix(8))
    }

    private var term: String { text.trimmed }
    private var exact: CatalogEntry? {
        alphabetic.first { $0.name.localizedCaseInsensitiveCompare(term) == .orderedSame }
    }
    private var matches: [CatalogEntry] {
        term.isEmpty ? alphabetic : alphabetic.filter { $0.name.localizedStandardContains(term) }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if loading { ProgressView("Loading \(kind.rawValue)s…") }
            if more {
                Button("Back to \(kind.rawValue)s", systemImage: "chevron.left") {
                    more = false
                    text = ""
                }
                .buttonStyle(ConfettiButtonStyle(.tertiary))
                other
                if matches.isEmpty && !term.isEmpty {
                    Text("No matching \(kind.rawValue)s").font(ConfettiFont.detail).foregroundStyle(ConfettiColor.muted)
                }
                Text("A to Z").font(ConfettiFont.subheading)
                grid(matches.isEmpty ? alphabetic : matches)
            } else {
                LazyVGrid(columns: columns, spacing: 8) {
                    ForEach(featured) { tile($0) }
                    Button {
                        more = true
                        text = ""
                    } label: {
                        tileFace("More", active: false) { Image(systemName: "ellipsis").frame(height: 34) }
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("More \(kind.rawValue)s")
                }
                if kind == .store { other }
                let extraSelections = selected.filter { entry in !featured.contains { $0.id == entry.id } }
                if !extraSelections.isEmpty { grid(extraSelections) }
            }
            if let onClear {
                LazyVGrid(columns: columns, spacing: 8) {
                    Button(action: onClear) {
                        tileFace("No brand", active: selected.isEmpty) {
                            Image(systemName: "xmark").frame(height: 34)
                        }
                    }
                    .buttonStyle(.plain)
                    .accessibilityAddTraits(selected.isEmpty ? .isSelected : [])
                }
            }
            if let error {
                ErrorNotice(message: error)
                Button("Reload \(kind.rawValue)s") { Task { await load() } }
                    .buttonStyle(ConfettiButtonStyle(.tertiary))
            }
        }
        .disabled(busy)
        .task { await load() }
    }

    private var other: some View {
        ConfettiCard(padding: 10) {
            VStack(alignment: .leading, spacing: 6) {
                GiftSheetField(title: more ? "Search \(kind.rawValue)s" : "Other") {
                    TextField("Type a \(kind.rawValue)", text: $text)
                        .accessibilityLabel("Type a \(kind.rawValue)")
                        .submitLabel(.done)
                        .onSubmit(add)
                }
                if !term.isEmpty && !(more && exact != nil) {
                    Button(exact.map { "Select “\($0.name)”" } ?? "Add “\(term)”", action: add)
                        .buttonStyle(ConfettiButtonStyle(.secondary, expands: true))
                        .disabled(term.count > 255)
                }
            }
        }
    }

    private func grid(_ entries: [CatalogEntry]) -> some View {
        LazyVGrid(columns: columns, spacing: 8) {
            ForEach(entries) { tile($0) }
        }
    }

    private func tile(_ entry: CatalogEntry) -> some View {
        let active = selected.contains { $0.id == entry.id }
        let guessed = entry.id == suggested?.id
        return Button { onSelect(entry) } label: {
            tileFace(entry.name, active: active, guessed: guessed) {
                CatalogMark(entry: entry, client: model.client) {
                    let colors = [ConfettiColor.butter, ConfettiColor.pink, ConfettiColor.mint, ConfettiColor.lavender]
                    Text(entry.name.prefix(1).uppercased())
                        .font(ConfettiFont.subheading)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .background(colors[entry.id % colors.count], in: RoundedRectangle(cornerRadius: 8))
                }
                .frame(width: 34, height: 34)
                .accessibilityHidden(true)
            }
        }
        .buttonStyle(.plain)
        .accessibilityLabel(guessed ? "\(entry.name), from the name" : entry.name)
        .accessibilityAddTraits(active ? .isSelected : [])
    }

    private func tileFace<Mark: View>(_ name: String, active: Bool, guessed: Bool = false,
                                      @ViewBuilder mark: () -> Mark) -> some View {
        let shape = RoundedRectangle(cornerRadius: 16)
        return VStack(spacing: 4) {
            mark()
            Text(name).font(ConfettiFont.label).multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
            if guessed { Text("from the name").font(ConfettiFont.caption).foregroundStyle(theme.accent) }
        }
        .padding(.horizontal, 4)
        .padding(.vertical, 8)
        .frame(maxWidth: .infinity, minHeight: 90)
        .background(ConfettiColor.surface, in: shape)
        .overlay { shape.strokeBorder(active ? theme.accent : ConfettiColor.line, lineWidth: active ? 2 : 1) }
        .overlay(alignment: .topTrailing) {
            if active {
                Image(systemName: "checkmark.circle.fill")
                    .foregroundStyle(ConfettiColor.onAccent, theme.accent)
                    .padding(6)
                    .accessibilityHidden(true)
            }
        }
        .contentShape(shape)
    }

    private func load() async {
        loading = true
        defer { loading = false }
        async let recent = model.client.catalogRecents(kind)
        do {
            let entries = try await model.client.catalog(kind)
            guard !Task.isCancelled else { return }
            directory = entries
            error = nil
        } catch {
            guard !Task.isCancelled else { return }
            self.error = "Couldn’t load \(kind.rawValue)s."
        }
        if let entries = try? await recent, !Task.isCancelled { recents = entries }
    }

    private func add() {
        guard !busy, (1...255).contains(term.count) else { return }
        if let exact {
            if !selected.contains(where: { $0.id == exact.id }) { onSelect(exact) }
            text = ""
            return
        }
        let name = term
        busy = true
        error = nil
        Task {
            defer { busy = false }
            do {
                let entry = try await model.client.createCatalogEntry(kind, name: name)
                directory.removeAll { $0.id == entry.id }
                directory.append(entry)
                if !selected.contains(where: { $0.id == entry.id }) { onSelect(entry) }
                text = ""
            } catch {
                if (error as? APIError)?.isUnauthorized == true { model.handle(error) }
                else { self.error = error.localizedDescription }
            }
        }
    }
}
