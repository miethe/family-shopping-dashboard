import FamilyGiftingKit
import PhotosUI
import SwiftUI

struct GiftPhotoStep: View {
    let model: AppModel
    @Binding var draft: GiftSheetDraft
    let brand: CatalogEntry?
    @Binding var busy: Bool
    let lookupEntry: GiftLookupEntry
    let onLookup: () -> Void
    @State private var item: PhotosPickerItem?
    @State private var camera = false
    @State private var error: String?

    var body: some View {
        ConfettiCard {
            VStack(spacing: 8) {
                GiftPicture(model: model, imageURL: draft.imageUrl, state: ClosetState(status: draft.status),
                            brand: brand, localPhoto: draft.photo.flatMap { UIImage(data: $0) })
                    .frame(width: 180, height: 180)
                Text("This is how it looks for now").font(ConfettiFont.caption).foregroundStyle(ConfettiColor.muted)
            }
            .frame(maxWidth: .infinity)
        }
        ConfettiCard(padding: 12) {
            VStack(spacing: 0) {
                Button {
                    if UIImagePickerController.isSourceTypeAvailable(.camera) { camera = true }
                    else { error = "Camera unavailable. You can choose a photo instead." }
                } label: {
                    action("Take a photo")
                }.buttonStyle(.plain)
                Divider()
                PhotosPicker(selection: $item, matching: .images) { action("Choose a photo") }
                    .buttonStyle(.plain)
                if lookupEntry != .hidden {
                    Divider()
                    Button(action: onLookup) {
                        HStack {
                            Text("Find pictures").font(ConfettiFont.label)
                            Spacer()
                            if lookupEntry == .premium { PremiumPill() }
                            Image(systemName: "chevron.right").font(.caption).foregroundStyle(ConfettiColor.muted)
                        }
                        .frame(minHeight: 44)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("gift-lookup")
                }
                if draft.photo != nil || draft.imageUrl != nil {
                    Divider()
                    Button("Remove picture") {
                        draft.photo = nil
                        draft.uploadedPhoto = nil
                        draft.imageUrl = nil
                    }
                    .buttonStyle(ConfettiButtonStyle(.tertiary))
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
        }
        .disabled(busy)
        if let error { ErrorNotice(message: error) }
        Color.clear.frame(height: 0)
            .fullScreenCover(isPresented: $camera) {
                GiftCamera {
                    camera = false
                    if let image = $0 {
                        setPhoto(image.jpegData(compressionQuality: 0.9))
                    }
                }
                .ignoresSafeArea()
            }
            .onChange(of: item) { _, selection in
                guard let selection else { return }
                busy = true
                error = nil
                Task {
                    defer { busy = false; item = nil }
                    do {
                        let data = try await selection.loadTransferable(type: Data.self)
                        try await preparePhoto(data)
                    } catch {
                        self.error = error.localizedDescription
                    }
                }
            }
    }

    nonisolated private func action(_ text: String) -> some View {
        HStack {
            Text(text).font(ConfettiFont.label)
            Spacer()
            Image(systemName: "chevron.right").font(.caption).foregroundStyle(ConfettiColor.muted)
        }
        .frame(minHeight: 44)
        .contentShape(Rectangle())
    }

    private func setPhoto(_ bytes: Data?) {
        error = nil
        busy = true
        Task {
            defer { busy = false }
            do {
                try await preparePhoto(bytes)
            } catch {
                self.error = error.localizedDescription
            }
        }
    }
    private func preparePhoto(_ bytes: Data?) async throws {
        guard let bytes else { throw PhotoPreparationError.unreadable }
        let jpeg = try await Task.detached(priority: .userInitiated) { try preparePhotoJPEG(bytes) }.value
        draft.photo = jpeg
        draft.uploadedPhoto = nil
    }
}

private struct GiftCamera: UIViewControllerRepresentable {
    let onResult: (UIImage?) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(onResult: onResult) }

    func makeUIViewController(context: Context) -> UIImagePickerController {
        let controller = UIImagePickerController()
        controller.sourceType = .camera
        controller.delegate = context.coordinator
        return controller
    }

    func updateUIViewController(_ controller: UIImagePickerController, context: Context) {}

    final class Coordinator: NSObject, UIImagePickerControllerDelegate, UINavigationControllerDelegate {
        let onResult: (UIImage?) -> Void

        init(onResult: @escaping (UIImage?) -> Void) { self.onResult = onResult }

        func imagePickerController(_ picker: UIImagePickerController,
                                   didFinishPickingMediaWithInfo info: [UIImagePickerController.InfoKey: Any]) {
            onResult(info[.originalImage] as? UIImage)
        }

        func imagePickerControllerDidCancel(_ picker: UIImagePickerController) { onResult(nil) }
    }
}
