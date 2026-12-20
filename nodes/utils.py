import bpy


class Node:
    def draw_buttons(self, context, layout):
        pass

    def createNodetree(self, name):
        pass

    def getNodetree(self, name):
        self.createNodetree(name)

    def value_set(self, obj, path, value):
        if "." in path:
            path_prop, path_attr = path.rsplit(".", 1)
            obj = obj.path_resolve(path_prop)
        else:
            path_attr = path
        setattr(obj, path_attr, value)


class GeometryNode(Node, bpy.types.GeometryNodeCustomGroup):
    pass
