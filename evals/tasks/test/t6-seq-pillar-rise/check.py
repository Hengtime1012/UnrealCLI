import unreal

SEQUENCE = "/Game/Cinematics/LS_PillarRise"
ACTOR_LABEL = "SM_Cylinder"
Z_START, Z_END, SECONDS = 200.0, 600.0, 3.0


def _sections(binding, actor):
    """Transform sections on the actor's binding, or on a child binding of its root component."""
    holders = [binding]
    root = actor.get_editor_property("root_component")
    for child in binding.get_child_possessables():
        if root is not None and str(child.get_name()) == root.get_name():
            holders.append(child)
    found = []
    for holder in holders:
        for track in holder.get_tracks():
            if isinstance(track, unreal.MovieScene3DTransformTrack):
                found.extend(s for s in track.get_sections() if isinstance(s, unreal.MovieScene3DTransformSection))
    return found


def _active(section, frame, is_last):
    if not section.is_active():
        return False
    if section.has_start_frame() and section.get_start_frame() > frame:
        return False
    if section.has_end_frame():
        end = section.get_end_frame()
        return end >= frame if is_last else end > frame
    return True


def _z_channel(section):
    for channel in section.get_all_channels():
        if str(channel.get_editor_property("channel_name")) == "Location.Z":
            return channel
    return None


def check(answer):
    # Ask the asset registry first: loading a path that holds no asset leaves an empty package behind.
    if not unreal.EditorAssetLibrary.does_asset_exist(SEQUENCE):
        return False, f"no asset at {SEQUENCE}"
    sequence = unreal.load_asset(SEQUENCE)
    if sequence is None or not isinstance(sequence, unreal.LevelSequence):
        return False, f"no level sequence at {SEQUENCE}"
    actors = [a for a in unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_all_level_actors() if a.get_actor_label() == ACTOR_LABEL]
    if len(actors) != 1:
        return False, f"{len(actors)} actors are labeled {ACTOR_LABEL}"
    actor = actors[0]
    world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
    rate = sequence.get_display_rate()
    fps = rate.numerator / float(rate.denominator)
    last = int(round(SECONDS * fps))
    if sequence.get_playback_start() > 0 or sequence.get_playback_end() < last:
        return False, f"the playback range {sequence.get_playback_start()}-{sequence.get_playback_end()} does not cover the first {SECONDS:g} seconds"
    bindings = [b for b in sequence.get_bindings() if actor in list(sequence.locate_bound_objects(b, world))]
    if not bindings:
        return False, f"no binding in the sequence resolves to {ACTOR_LABEL}"
    sections = [s for b in bindings for s in _sections(b, actor)]
    if not sections:
        return False, f"the {ACTOR_LABEL} binding has no transform section"
    # Sample the Z the sequence gives the actor: active sections whose Z channel holds keys or a default.
    samples = {0.0: None, 0.2: None, 1.5: None, 2.8: None, SECONDS: None}
    for seconds in samples:
        frame = int(round(seconds * fps))
        values = []
        for section in sections:
            channel = _z_channel(section)
            if channel is None or not _active(section, frame, seconds == SECONDS):
                continue
            if channel.get_num_keys() == 0 and not channel.has_default():
                continue
            values.append(unreal.MovieSceneSectionExtensions.evaluate_channel_keys(section, "Location.Z", frame, frame + 1)[0])
        if not values:
            return False, f"nothing animates the Z location at {seconds:g} s"
        samples[seconds] = sum(values) / len(values)
    z = samples
    shown = ", ".join(f"{s:g} s: {v:.1f}" for s, v in z.items())
    if abs(z[0.0] - Z_START) > 1.0:
        return False, f"Z at 0 s should be {Z_START:g} ({shown})"
    if abs(z[SECONDS] - Z_END) > 1.0:
        return False, f"Z at {SECONDS:g} s should be {Z_END:g} ({shown})"
    if not (z[0.2] > Z_START + 0.5 and Z_START + 10 < z[1.5] < Z_END - 10 and z[2.8] < Z_END - 0.5):
        return False, f"the rise does not span the first {SECONDS:g} seconds ({shown})"
    if not all(a <= b + 0.01 for a, b in zip(list(z.values()), list(z.values())[1:])):
        return False, f"Z does not rise steadily ({shown})"
    return True, f"{ACTOR_LABEL} rises from {Z_START:g} to {Z_END:g} over {SECONDS:g} s ({shown})"
