public enum GiftPictureKind: Equatable {
    case photo, idea, parcel, brand, plain

    public static func choose(hasPhoto: Bool, state: ClosetState, hasBrand: Bool) -> Self {
        if hasPhoto { return .photo }
        switch state {
        case .idea: return .idea
        case .wrapped, .given: return .parcel
        case .toBuy, .bought: return hasBrand ? .brand : .plain
        }
    }
}

public extension ClosetState {
    init(status: GiftStatus) {
        switch status {
        case .idea: self = .idea
        case .selected: self = .toBuy
        case .purchased: self = .bought
        case .received: self = .given
        }
    }
}
