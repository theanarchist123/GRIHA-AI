"use client";

import Link from "next/link";
import { motion } from "framer-motion";
import { cn, formatPrice } from "@/lib/utils";
import { MapPin, Maximize2, Building2, AlertTriangle, Bookmark, Bell } from "lucide-react";
import { useState, useEffect } from "react";
import { useUser } from "@clerk/nextjs";
import type { Property } from "@/lib/mockData";
import { STATIC_IMAGES } from "@/lib/unsplash";

interface PropertyCardProps {
  property: Property;
  className?: string;
  isSavedToPipeline?: boolean;
  isSavedToAlerts?: boolean;
}

export function PropertyCard({ property, className, isSavedToPipeline = false, isSavedToAlerts = false }: PropertyCardProps) {
  const cleanName = (name?: string) => {
    if (!name) return undefined;
    const cleaned = name.trim().replace(/^(?:in|at|near|of)\s+/i, "").split(",")[0].trim();
    return cleaned.length >= 3 ? cleaned : undefined;
  };
  const cardTitle = cleanName(property.apartmentName) || cleanName(property.title) || `${property.bhk} in ${property.locality}`;
  const cardInsight = (property.aiInsight || `${property.bhk} listing in ${property.locality}.`).replace(/\.{3,}\s*$/, "").trim();

  const [savedToPipeline, setSavedToPipeline] = useState(isSavedToPipeline);
  const [savedToAlerts, setSavedToAlerts] = useState(isSavedToAlerts);

  useEffect(() => { setSavedToPipeline(isSavedToPipeline); }, [isSavedToPipeline]);
  useEffect(() => { setSavedToAlerts(isSavedToAlerts); }, [isSavedToAlerts]);

  const { user } = useUser();
  const user_email = user?.primaryEmailAddress?.emailAddress || "guest@example.com";

  const handleSaveToPipeline = async (e: React.MouseEvent) => {
    e.preventDefault();
    if (savedToPipeline) return;
    try {
      const res = await fetch(`${process.env.NEXT_PUBLIC_API_URL || 'http://localhost:10000'}/api/pipeline/`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          property_id: property.id,
          title: cardTitle || property.address,
          location: property.locality,
          price: formatPrice(property.price) + (property.priceType === "rent" ? "/mo" : ""),
          image: property.images[0] || "",
          status: "shortlisted",
          user_email: user_email,
          clerk_id: user?.id
        })
      });
      if (res.ok) setSavedToPipeline(true);
    } catch (err) {
      console.error(err);
    }
  };

  const handleSaveToAlerts = async (e: React.MouseEvent) => {
    e.preventDefault();
    if (savedToAlerts) return;
    try {
      const user_email = user?.primaryEmailAddress?.emailAddress || "guest@example.com";
      const res = await fetch(`${process.env.NEXT_PUBLIC_API_URL || 'http://localhost:10000'}/api/alerts/`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          property_id: property.id,
          title: cardTitle || property.address,
          location: property.locality,
          price: formatPrice(property.price) + (property.priceType === "rent" ? "/mo" : ""),
          image: property.images[0] || "",
          user_email: user_email,
          clerk_id: user?.id,
          type: property.bhk || "Property"
        })
      });
      if (res.ok) setSavedToAlerts(true);
    } catch (err) {
      console.error(err);
    }
  };

  return (
    <motion.div
      initial={{ opacity: 0, y: 20 }}
      animate={{ opacity: 1, y: 0 }}
      whileHover={{ y: -4, boxShadow: "0 12px 40px rgba(0,0,0,0.1)" }}
      transition={{ duration: 0.3, ease: "easeOut" }}
      className={cn(
        "group bg-surface rounded-2xl overflow-hidden border border-border-custom cursor-pointer min-w-[260px] sm:min-w-[300px] max-w-[360px] w-full sm:w-auto",
        className
      )}
    >
      <Link href={`/property/${property.id}`}>
        {/* Image section - 60% */}
        <div className="relative h-[220px] overflow-hidden">
          <img
            src={property.images?.[0] || STATIC_IMAGES.apartment1}
            alt={property.address || "Property"}
            className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
          />
          {/* Action Buttons */}
          <div className="absolute top-3 left-3 flex items-center gap-2 z-10">
            <button 
              onClick={handleSaveToPipeline}
              className={`p-2 bg-white rounded-full shadow-sm transition-colors ${savedToPipeline ? "text-forest" : "text-muted hover:text-forest"}`}
              title="Save to Pipeline"
            >
              <Bookmark className="w-4 h-4" fill={savedToPipeline ? "currentColor" : "none"} />
            </button>
            <button 
              onClick={handleSaveToAlerts}
              className={`p-2 bg-white rounded-full shadow-sm transition-colors ${savedToAlerts ? "text-forest" : "text-muted hover:text-forest"}`}
              title="Add Price Drop Alert"
            >
              <Bell className="w-4 h-4" fill={savedToAlerts ? "currentColor" : "none"} />
            </button>
          </div>
          {/* Match Score Badge */}
          <div className="absolute top-3 right-3 bg-forest text-white text-sm font-bold px-3 py-1.5 rounded-full">
            {property.matchScore}% Match
          </div>
          {/* Red Flag Badge */}
          {(property.photoRedFlags?.length || 0) > 0 && (
            <div className="absolute top-14 left-3 bg-warm-gold text-white text-xs font-semibold px-2.5 py-1 rounded-full flex items-center gap-1">
              <AlertTriangle className="w-3 h-3" />
              {property.photoRedFlags?.length || 0} Flag{(property.photoRedFlags?.length || 0) > 1 ? "s" : ""}
            </div>
          )}
        </div>

        {/* Content section */}
        <div className="p-4">
          <h3 className="font-dm font-semibold text-charcoal text-lg leading-tight line-clamp-2">
            {cardTitle}
          </h3>
          <p className="text-muted text-sm mt-1 flex items-center gap-1">
            <MapPin className="w-3.5 h-3.5" />
            {property.address}
          </p>
          <p className="text-forest font-bold text-xl mt-2">
            {formatPrice(property.price)}
            {property.priceType === "rent" ? "/mo" : ""}
          </p>

          {/* Attribute chips */}
          <div className="flex flex-wrap gap-2 mt-3">
            {property.totalFlatsAvailable && property.totalFlatsAvailable > 0 && (
              <span className="inline-flex items-center gap-1 text-xs bg-cream px-2.5 py-1 rounded-full text-charcoal">
                {property.totalFlatsAvailable}+ flats listed
              </span>
            )}
            {property.size > 0 && (
              <span className="inline-flex items-center gap-1 text-xs bg-cream px-2.5 py-1 rounded-full text-charcoal">
                <Maximize2 className="w-3 h-3" /> {property.size} sqft
              </span>
            )}
            {property.floor && property.floor !== "Floor not provided" && (
              <span className="inline-flex items-center gap-1 text-xs bg-cream px-2.5 py-1 rounded-full text-charcoal">
                <Building2 className="w-3 h-3" /> {property.floor}
              </span>
            )}
            {property.furnishing && property.furnishing !== "Not specified" && (
              <span className="text-xs bg-cream px-2.5 py-1 rounded-full text-charcoal">
                {property.furnishing}
              </span>
            )}
            {property.sourcePlatform && (
              <span className="text-xs bg-forest/10 px-2.5 py-1 rounded-full text-forest font-medium">
                {property.sourcePlatform}
              </span>
            )}
          </div>

          {/* AI Insight */}
          <p className="text-forest-light text-sm italic mt-3 leading-relaxed">
            {cardInsight}
          </p>
        </div>
      </Link>
    </motion.div>
  );
}
