"use client";
// Force webpack recompile

import { useState, useEffect } from "react";
import { Map, Car, Train, Loader2, ArrowRight } from "lucide-react";

import type { SelectedMarkerTarget } from "./MapInner";

interface CommuteCalcProps {
  propertyAddress: string;
  propertyLocality?: string;
  propertyCity: string;
  selectedDestination?: SelectedMarkerTarget | string;
}

export function CommuteCalc({ propertyAddress, propertyLocality, propertyCity, selectedDestination }: CommuteCalcProps) {
  const initialDestName = typeof selectedDestination === "string"
    ? selectedDestination
    : selectedDestination?.name || "";
  const [destination, setDestination] = useState(initialDestName);
  const [markerCoords, setMarkerCoords] = useState<{ lat?: number; lng?: number; originLat?: number; originLng?: number } | null>(null);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);

  // If the parent passes a new destination (e.g. from a map click), update the input box and coords
  useEffect(() => {
    if (!selectedDestination) return;
    if (typeof selectedDestination === "string") {
      setDestination(selectedDestination);
      setMarkerCoords(null);
    } else {
      setDestination(selectedDestination.name);
      setMarkerCoords({
        lat: selectedDestination.lat,
        lng: selectedDestination.lng,
        originLat: selectedDestination.originLat,
        originLng: selectedDestination.originLng,
      });
    }
  }, [selectedDestination]);

  const calculateCommute = async () => {
    if (!destination.trim()) return;
    
    setLoading(true);
    setError(null);
    setResult(null);
    
    try {
      const originParts = [propertyAddress, propertyLocality, propertyCity]
        .map((p) => (p || "").trim())
        .filter(Boolean);
      const fullOrigin = Array.from(new Set(originParts)).join(", ");
      const params = new URLSearchParams({
        origin: fullOrigin,
        destination: destination.trim(),
      });
      if (propertyCity) params.set("city", propertyCity);
      if (markerCoords && typeof markerCoords.lat === "number" && typeof markerCoords.lng === "number") {
        params.set("dest_lat", String(markerCoords.lat));
        params.set("dest_lon", String(markerCoords.lng));
      }
      if (markerCoords && typeof markerCoords.originLat === "number" && typeof markerCoords.originLng === "number") {
        params.set("orig_lat", String(markerCoords.originLat));
        params.set("orig_lon", String(markerCoords.originLng));
      }

      const res = await fetch(`${process.env.NEXT_PUBLIC_API_URL || 'http://localhost:10000'}/api/properties/commute/calculate?${params.toString()}`);
      const json = await res.json();
      
      if (json.status === "success") {
        setResult(json.data);
      } else {
        setError(json.message || "Could not calculate commute.");
      }
    } catch (err) {
      setError("Network error. Please try again.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="bg-surface rounded-2xl border border-border-custom p-6">
      <h3 className="font-dm font-bold text-charcoal text-lg mb-5 flex items-center gap-2">
        <Map className="w-5 h-5 text-forest" />
        Commute Calculator
      </h3>
      
      <div className="mb-5">
        <label className="block text-xs font-dm font-semibold text-muted mb-2">Workplace or Frequent Destination</label>
        <div className="flex gap-3">
          <input
            id="commute-destination"
            name="commute-destination"
            type="text"
            value={destination}
            onChange={(e) => {
              setDestination(e.target.value);
              setMarkerCoords(null);
            }}
            onKeyDown={(e) => e.key === "Enter" && calculateCommute()}
            placeholder="e.g. Cyber City or MG Road"
            className="flex-1 px-4 py-2.5 bg-cream border border-border-custom rounded-xl text-sm font-dm focus:outline-none focus:border-forest"
          />
          <button 
            onClick={calculateCommute}
            disabled={loading || !destination.trim()}
            className="px-5 py-2.5 bg-charcoal text-cream font-dm font-semibold rounded-xl hover:bg-charcoal/90 transition-colors disabled:opacity-50"
          >
            {loading ? <Loader2 className="w-4 h-4 animate-spin" /> : "Calculate"}
          </button>
        </div>
        {error && <p className="text-xs text-danger font-dm mt-2">{error}</p>}
      </div>

      {result && (
        <div className="grid grid-cols-2 gap-4">
          <div className="bg-cream rounded-xl p-4 border border-border-custom">
            <div className="flex items-center gap-2 mb-2 text-charcoal">
              <Car className="w-4 h-4" />
              <span className="text-sm font-dm font-bold">Driving</span>
            </div>
            <p className="text-2xl font-playfair text-forest">{result.driving.duration_mins} min</p>
            <p className="text-xs font-dm text-muted mt-1">{result.driving.distance_km} km away</p>
          </div>
          
          <div className="bg-cream rounded-xl p-4 border border-border-custom">
            <div className="flex items-center gap-2 mb-2 text-charcoal">
              <Train className="w-4 h-4" />
              <span className="text-sm font-dm font-bold">Transit</span>
            </div>
            <p className="text-2xl font-playfair text-forest">{result.transit.duration_mins} min</p>
            <p className="text-xs font-dm text-muted mt-1">Includes approx. walking time</p>
          </div>
        </div>
      )}
    </div>
  );
}
