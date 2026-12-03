// Generated from Tokens/confetti.tokens.json by Scripts/generate-tokens.py.
#if canImport(SwiftUI)
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif

public enum ConfettiColor {
    private static func color(_ red: Double, _ green: Double, _ blue: Double, _ alpha: Double) -> Color {
        Color(.sRGB, red: red / 255, green: green / 255, blue: blue / 255, opacity: alpha / 255)
    }

    private static func adaptive(
        light: (Double, Double, Double, Double), dark: (Double, Double, Double, Double)
    ) -> Color {
        #if canImport(UIKit)
        Color(uiColor: UIColor { traits in
            let (r, g, b, a) = traits.userInterfaceStyle == .dark ? dark : light
            return UIColor(red: r / 255, green: g / 255, blue: b / 255, alpha: a / 255)
        })
        #else
        color(light.0, light.1, light.2, light.3)
        #endif
    }

    public static var paper: Color { adaptive(light: (250, 247, 240, 255), dark: (32, 30, 37, 255)) }
    public static var ink: Color { adaptive(light: (35, 36, 66, 255), dark: (246, 237, 242, 255)) }
    public static var muted: Color { adaptive(light: (104, 103, 120, 255), dark: (199, 188, 201, 255)) }
    public static var white: Color { color(255, 255, 255, 255) }
    public static var whiteHalf: Color { color(255, 255, 255, 128) }
    public static var clear: Color { color(0, 0, 0, 0) }
    public static var line: Color { adaptive(light: (230, 227, 219, 255), dark: (76, 65, 79, 255)) }
    public static var subtle: Color { adaptive(light: (236, 233, 223, 255), dark: (57, 50, 61, 255)) }
    public static var cobalt: Color { adaptive(light: (53, 77, 232, 255), dark: (167, 173, 255, 255)) }
    public static var blue: Color { adaptive(light: (226, 231, 255, 255), dark: (48, 54, 93, 255)) }
    public static var pink: Color { adaptive(light: (255, 209, 223, 255), dark: (93, 48, 66, 255)) }
    public static var butter: Color { adaptive(light: (255, 223, 112, 255), dark: (79, 62, 33, 255)) }
    public static var mint: Color { adaptive(light: (199, 233, 217, 255), dark: (35, 72, 60, 255)) }
    public static var green: Color { adaptive(light: (35, 100, 72, 255), dark: (135, 213, 173, 255)) }
    public static var lavender: Color { adaptive(light: (233, 231, 252, 255), dark: (58, 50, 85, 255)) }
    public static var purple: Color { adaptive(light: (77, 67, 139, 255), dark: (204, 191, 255, 255)) }
    public static var selected: Color { adaptive(light: (255, 240, 180, 255), dark: (80, 61, 37, 255)) }
    public static var ochre: Color { adaptive(light: (112, 80, 0, 255), dark: (242, 204, 122, 255)) }
    public static var purchased: Color { adaptive(light: (220, 228, 255, 255), dark: (50, 63, 100, 255)) }
    public static var purchasedInk: Color { adaptive(light: (41, 67, 167, 255), dark: (191, 203, 255, 255)) }
    public static var received: Color { adaptive(light: (206, 238, 221, 255), dark: (37, 72, 63, 255)) }
    public static var cranberry: Color { adaptive(light: (190, 36, 73, 255), dark: (255, 160, 182, 255)) }
    public static var christmasPaper: Color { adaptive(light: (255, 246, 237, 255), dark: (37, 29, 35, 255)) }
    public static var christmasAccentSoft: Color { adaptive(light: (255, 224, 230, 255), dark: (84, 45, 64, 255)) }
    public static var christmasDoor: Color { adaptive(light: (255, 245, 223, 255), dark: (60, 47, 36, 255)) }
    public static var christmasDoorInk: Color { adaptive(light: (174, 36, 68, 255), dark: (255, 167, 187, 255)) }
    public static var christmasDoorStroke: Color { adaptive(light: (220, 128, 146, 255), dark: (143, 87, 112, 255)) }
    public static var christmasDoorShadow: Color { adaptive(light: (133, 23, 53, 255), dark: (42, 29, 36, 255)) }
    public static var surface: Color { adaptive(light: (255, 255, 255, 255), dark: (45, 40, 50, 255)) }
    public static var onAccent: Color { adaptive(light: (255, 255, 255, 255), dark: (37, 24, 38, 255)) }
}

public enum ConfettiTheme: String, Sendable {
    case everyday
    case christmas

    public var paper: Color {
        switch self {
        case .everyday: ConfettiColor.paper
        case .christmas: ConfettiColor.christmasPaper
        }
    }

    public var accent: Color {
        switch self {
        case .everyday: ConfettiColor.cobalt
        case .christmas: ConfettiColor.cranberry
        }
    }

    public var accentSoft: Color {
        switch self {
        case .everyday: ConfettiColor.blue
        case .christmas: ConfettiColor.christmasAccentSoft
        }
    }

    public var birthdayFill: Color {
        switch self {
        case .everyday: ConfettiColor.butter
        case .christmas: ConfettiColor.mint
        }
    }

    public var brandBackground: Color {
        switch self {
        case .everyday: ConfettiColor.pink
        case .christmas: ConfettiColor.mint
        }
    }

    public var countdownFill: Color {
        switch self {
        case .everyday: ConfettiColor.clear
        case .christmas: ConfettiColor.christmasDoor
        }
    }

    public var countdownInk: Color {
        switch self {
        case .everyday: ConfettiColor.white
        case .christmas: ConfettiColor.christmasDoorInk
        }
    }

    public var countdownStroke: Color {
        switch self {
        case .everyday: ConfettiColor.whiteHalf
        case .christmas: ConfettiColor.christmasDoorStroke
        }
    }
}

public enum ConfettiFont {
    public static var display: Font {
        .custom("Montserrat-Bold", size: 29, relativeTo: .largeTitle)
    }
    public static var heading: Font {
        .custom("Montserrat-Bold", size: 18, relativeTo: .title2)
    }
    public static var subheading: Font {
        .custom("Montserrat-Bold", size: 16, relativeTo: .headline)
    }
    public static var body: Font {
        .custom("OpenSans", size: 16, relativeTo: .body)
    }
    public static var detail: Font {
        .custom("OpenSans", size: 14, relativeTo: .subheadline)
    }
    public static var caption: Font {
        .custom("OpenSans", size: 13, relativeTo: .caption)
    }
    public static var label: Font {
        .custom("Montserrat-Bold", size: 13, relativeTo: .subheadline)
    }
    public static var countdown: Font {
        .custom("Montserrat-Bold", size: 40, relativeTo: .largeTitle)
    }
    public static var countdownLabel: Font {
        .custom("OpenSans", size: 12, relativeTo: .caption)
    }
}

public enum ConfettiSpacing {
    public static let tiny: CGFloat = 4
    public static let small: CGFloat = 8
    public static let medium: CGFloat = 12
    public static let regular: CGFloat = 16
    public static let roomy: CGFloat = 20
    public static let large: CGFloat = 24
    public static let section: CGFloat = 32
    public static let wide: CGFloat = 40
    public static let spacious: CGFloat = 48
    public static let touchTarget: CGFloat = 44
}

public enum ConfettiRadius {
    public static let small: CGFloat = 8
    public static let medium: CGFloat = 15
    public static let large: CGFloat = 20
    public static let xLarge: CGFloat = 26
    public static let xxLarge: CGFloat = 30
    public static let xxxLarge: CGFloat = 36
    public static let door: CGFloat = 17
}

public struct ConfettiShadow: Sendable {
    public let color: Color
    public let radius: CGFloat
    public let x: CGFloat
    public let y: CGFloat

    public static var low: Self {
        Self(
            color: ConfettiColor.ink.opacity(0.04),
            radius: 0, x: 0, y: 2
        )
    }

    public static var medium: Self {
        Self(
            color: ConfettiColor.ink.opacity(0.1),
            radius: 24, x: 0, y: 8
        )
    }

    public static var high: Self {
        Self(
            color: ConfettiColor.ink.opacity(0.19),
            radius: 80, x: 0, y: 25
        )
    }

    public static var christmasDoor: Self {
        Self(
            color: ConfettiColor.christmasDoorShadow.opacity(1),
            radius: 0, x: 4, y: 5
        )
    }
}
#endif
