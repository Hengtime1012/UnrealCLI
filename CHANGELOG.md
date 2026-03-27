# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added
- TypeScript strict mode across MCP server codebase
- Comprehensive test suite for registry loading, transport, and recipe engine
- CI pipeline with typecheck, lint, and test stages
- Production hardening: input validation, timeout handling, connection health checks
- Transaction support planning (GEditor->BeginTransaction integration)

### Changed
- CI hardened to run all npm commands within the mcp-server directory

## [0.1.0] - 2026-03-20

### Added
- Initial release of UnrealCLI with 323 bridge commands across 24 domains
- 9 MCP tools: unreal_call, unreal_engine_call, unreal_read_property, unreal_write_property, unreal_verify_asset, unreal_discover, unreal_batch, unreal_recipe, unreal_editor
- Recipe engine for multi-step workflows with interpolation syntax
- 6 pre-built recipes: weather_system, third_person_character, pbr_master_material, ai_enemy, cinematic_sequence, game_hud
- UCLIBridge C++ plugin with structured error responses (ok/value/error/hint)
- Direct access to 11,540+ engine UFUNCTIONs via Remote Control
- Auto-generated registry from C++ UFUNCTION metadata
- Asset verification after creation steps
- Structured error envelopes with hint fields for LLM self-correction

### Fixed
- Trailing-slash crash in all PackagePath parameters — paths like `/Game/Maps/` no longer cause assertion failures
- Safety nets for MCP server: verify writes read back the value to detect silent failures, validate parameter names against registry before sending, unwrap structured envelopes to surface errors
- CI configuration: npm commands now run in the correct mcp-server directory
