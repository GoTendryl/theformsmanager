import 'dart:typed_data';

/// A file the user chose, not yet loaded.
class PickedFile {
  PickedFile(this.name, this.read);
  final String name;
  final Future<Uint8List> Function() read;
}

/// Getting files in and out. Kept apart so that a desktop version only needs to replace this.
abstract interface class Files {
  Future<List<PickedFile>> pick();
  Stream<List<PickedFile>> get dropped;

  /// Whether files are being held over the window.
  Stream<bool> get dragging;
  void save(String url);
}
