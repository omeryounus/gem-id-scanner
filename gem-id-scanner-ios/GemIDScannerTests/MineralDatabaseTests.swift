import Testing
@testable import GemIDScanner

struct MineralDatabaseTests {
    let database = MineralDatabase.shared

    @Test func exactNamesResolve() {
        for mineral in database.allMinerals {
            #expect(database.find(exactName: mineral.name)?.name == mineral.name)
        }
    }

    @Test func aliasesResolveToTheSameSpecies() {
        #expect(database.find(exactName: "Peridot")?.name == "Olivine")
        #expect(database.find(exactName: "Olivine (Peridot)")?.name == "Olivine")
        #expect(database.find(exactName: "Selenite")?.name == "Gypsum")
        #expect(database.find(exactName: "Ruby (Corundum)")?.name == "Corundum")
        #expect(database.find(exactName: "Tigers Eye")?.name == "Tiger's Eye")
        #expect(database.find(exactName: "  rose   quartz ")?.name == "Rose Quartz")
    }

    @Test func offCatalogNamesDoNotResolve() {
        // These used to land on an unrelated entry through substring matching.
        #expect(database.find(exactName: "Diamond") == nil)
        #expect(database.find(exactName: "Glass") == nil)
        #expect(database.find(exactName: "Qu") == nil)
        #expect(database.find(exactName: "") == nil)
        #expect(database.find(byName: "ite") == nil)
    }

    @Test func misnomersAreNotAliases() {
        // Howlite lists "White Turquoise (misnomer)"; real white turquoise is not howlite.
        #expect(database.find(exactName: "White Turquoise") == nil)
    }

    @Test func displayNamesMatchOnTrailingWords() {
        #expect(database.find(byName: "Purple Fluorite")?.name == "Fluorite")
        #expect(database.find(byName: "Moss Agate")?.name == "Agate")
        #expect(database.find(byName: "Fire Agate")?.name == "Fire Agate")
        // A trailing-word match is not used for model output.
        #expect(database.find(exactName: "Purple Fluorite") == nil)
    }
}
