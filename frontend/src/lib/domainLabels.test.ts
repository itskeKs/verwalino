import { expect, it } from "vitest";
import { formatDecimal } from "./format";
import { managementLabel, usageLabel, originLabel, runLabel, categoryLabel, apportionabilityLabel, distributionLabel, documentLabels, usageLabels, managementLabels, originLabels, runLabels, meterTypeLabel } from "./domainLabels";

it("formats quantities exactly with German separators", () => {
  expect(formatDecimal("12345678901234567.000001")).toBe("12.345.678.901.234.567,000001");
  expect(formatDecimal("60.00")).toBe("60,00");
  expect(formatDecimal(null)).toBe("—");
});

it("reads business labels instead of wire values", () => {
  expect(categoryLabel({ label: "Gebäudeversicherung" })).toBe("Gebäudeversicherung");
  expect(apportionabilityLabel("UMLAGEFAEHIG")).toBe("Voll umlagefähig");
  expect([distributionLabel("WOHNFLAECHE"), documentLabels.active, usageLabels.WOHNUNG,
    managementLabels.MIET, originLabels.MANUAL, runLabels.BK_MIETER])
    .toEqual(["Fläche", "Aktiv", "Wohnung", "Mietobjekt", "Manuell", "Betriebskostenabrechnung"]);
});

it("writes the key of the Miteigentumsanteile out wherever a key is read, from one function", () => {
  expect(distributionLabel("MEA")).toBe("Miteigentumsanteile");
  expect([distributionLabel("VERBRAUCH"), distributionLabel("EXTERNE_ABRECHNUNG"), distributionLabel(null)]).toEqual(["Verbrauch", "Extern", "—"]);
});

it("names unknown management, usage, origin and run values in German", () => {
  expect(managementLabel("NEW")).toBe("Unbekannte Verwaltungsart");
  expect(usageLabel("WOHNUNG")).toBe("Wohnung");
  expect(usageLabel("NEW")).toBe("Unbekannte Nutzungsart");
  expect(originLabel("NEW")).toBe("Unbekannte Quelle");
  expect(runLabel("NEW")).toBe("Unbekannter Abrechnungstyp");
});

it("shows a meter type code in German and any other text as stored", () => {
  expect(["KALTWASSER", "WARMWASSER", "HEIZUNG", "STROM", "GAS"].map(meterTypeLabel)).toEqual(["Kaltwasser", "Warmwasser", "Heizung", "Strom", "Gas"]);
  expect([" kaltwasser ", "Heizung"].map(meterTypeLabel)).toEqual(["Kaltwasser", "Heizung"]);
  expect([meterTypeLabel("Zwischenzähler"), meterTypeLabel("toString"), meterTypeLabel("")]).toEqual(["Zwischenzähler", "toString", ""]);
});
