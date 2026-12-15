// Shared UI/formatting/emoji utilities for AWS frontend pages

const PLAKORO_DATA_VERSION = "2026-12-14-evolution-display";

const TYPE_IMAGE_NAMES = {
    "くさ": "grass",
    "ほのお": "fire",
    "みず": "water",
    "かみなり": "electric",
    "ちょう": "psychic",
    "とう": "fighting",
    "あく": "dark",
    "はがね": "steel",
    "ドラゴン": "dragon",
    "そら": "flying",
    "むしょく": "normal",
};

let _emojiData = null;

function escapeHTML(value) {
    return String(value ?? "").replace(/[&<>"']/g, ch => ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;",
    })[ch]);
}

function formatRate(wins, battles) {
    return battles ? (wins / battles * 100).toFixed(1) : "0.0";
}

function formatPercentage(value) {
    return Number(value || 0).toFixed(1);
}

function formatTurnOrder(firstPlayer, isPlayer1) {
    if (firstPlayer == null) return "不明";
    return (isPlayer1 && firstPlayer === 1) || (!isPlayer1 && firstPlayer === 2)
        ? "先攻"
        : "後攻";
}

async function loadEmojiData(assetPrefix = "") {
    try {
        const response = await fetch(`${assetPrefix}data/emoji.json?v=${PLAKORO_DATA_VERSION}`);
        if (response.ok) {
            _emojiData = await response.json();
        }
    } catch (error) {
        console.error(error);
    }
    return _emojiData || { pokemon: [] };
}

function getEmojiByPokemonId(pokemonId) {
    return _emojiData?.pokemon?.find(p => p.id === pokemonId) || null;
}

function getEmojiImageId(pokemonId) {
    const emoji = getEmojiByPokemonId(pokemonId);
    const match = emoji?.emoji?.match(/<:([^:]+):(\d+)>/);
    return match ? match[2] : null;
}

function getPokemonIdentityHTML(name, pokemonId, options = {}) {
    const { assetPrefix = "", asLink = true, className = "" } = options;
    const imageId = getEmojiImageId(pokemonId);
    const safeName = escapeHTML(name);
    const image = imageId
        ? `<img src="${assetPrefix}assets/images/emoji_images/${imageId}.webp" alt="${safeName}" class="pokemon-emoji" onerror="this.style.display='none'">`
        : "";
    if (asLink) {
        return `<a class="pokemon-detail-link" href="${assetPrefix}characters/character.html?id=${encodeURIComponent(pokemonId)}">${image}<span>${safeName}</span></a>`;
    }
    return `<span class="pokemon-name-bold ${className}">${image}<span>${safeName}</span></span>`;
}

function getTypeImagesHTML(types, options = {}) {
    const { assetPrefix = "", wrapItem = true } = options;
    return [...new Set((types || []).filter(Boolean))].map(type => {
        const imageName = TYPE_IMAGE_NAMES[type];
        if (!imageName) return "";
        const img = `<img src="${assetPrefix}assets/images/type_images/${imageName}.webp" alt="${escapeHTML(type)}" class="type-emoji" onerror="this.style.display='none'">`;
        return wrapItem ? `<span class="type-item">${img}</span>` : img;
    }).join("");
}

function renderOrderStatsHTML(order) {
    const groups = [
        { label: "先攻", data: order.first },
        { label: "後攻", data: order.second },
    ];
    if (order.unknown && order.unknown.battles > 0) {
        groups.push({ label: "不明", data: order.unknown });
    }
    return groups.map(group => {
        const b = group.data.battles;
        const w = group.data.wins;
        const rate = formatRate(w, b);
        return `<div class="order-stat"><div class="order-stat-top"><strong>${group.label}</strong><b>${rate}%</b></div><div class="detail-meter"><span style="width:${rate}%"></span></div><span>${b}戦 ${w}勝 ${b - w}敗</span></div>`;
    }).join("");
}
